#!/usr/bin/env python3
"""repo_guard.py names what changed in a repository during a review, and the review runs it."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REVIEW = PLUGIN / "skills" / "typescript-review"
GUARD = REVIEW / "scripts" / "repo_guard.py"
SKILL = REVIEW / "SKILL.md"
COMMAND = PLUGIN / "commands" / "review.md"
README = PLUGIN / "README.md"


def flat(text: str) -> str:
    return " ".join(text.split())


@unittest.skipIf(not shutil.which("git"), "needs git")
class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.state = Path(self.tmp.name) / "state.json"
        self.git("init", "-q")
        for key, value in (("user.name", "dev"), ("user.email", "dev@example.com"), ("commit.gpgsign", "false")):
            self.git("config", key, value)
        self.write("a.ts", "export const a = 1;\n")
        self.write("b.ts", "export const b = 1;\n")
        self.write(".gitignore", "out/\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=str(self.repo), check=True, capture_output=True)

    def write(self, path: str, text: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def run_guard(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(GUARD), *args, "--repo", str(self.repo)],
                              capture_output=True, text=True)

    def snapshot(self) -> None:
        out = self.run_guard("snapshot", "--out", str(self.state))
        self.assertEqual(out.returncode, 0, out.stderr)

    def changed(self, *expected: str) -> None:
        out = self.run_guard("check", str(self.state))
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        for text in expected:
            self.assertIn(text, out.stdout)

    def unchanged(self) -> None:
        out = self.run_guard("check", str(self.state))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("unchanged", out.stdout)

    def test_an_untouched_repository_is_unchanged(self):
        self.snapshot()
        self.unchanged()

    def test_dirt_that_was_there_before_is_not_a_change(self):
        self.write("a.ts", "export const a = 2;\n")
        self.write("new.ts", "x\n")
        self.snapshot()
        self.unchanged()

    def test_an_edited_added_or_deleted_file_is_named(self):
        self.snapshot()
        self.write("a.ts", "export const a = 2;\n")
        self.write("src/new file.ts", "x\n")
        (self.repo / "b.ts").unlink()
        self.changed("a.ts", "src/new file.ts", "b.ts")

    def test_a_second_edit_of_an_already_edited_file_is_a_change(self):
        self.write("a.ts", "export const a = 2;\n")
        self.snapshot()
        self.write("a.ts", "export const a = 3;\n")
        self.changed("a.ts")

    def test_an_edit_that_was_undone_by_the_review_is_a_change(self):
        self.write("a.ts", "export const a = 2;\n")
        self.snapshot()
        self.git("checkout", "--", "a.ts")
        self.changed("a.ts")

    def test_a_staged_change_is_named(self):
        self.write("a.ts", "export const a = 2;\n")
        self.snapshot()
        self.git("add", "a.ts")
        self.changed("staged", "a.ts")

    def test_a_new_commit_is_named(self):
        self.snapshot()
        self.git("commit", "-q", "--allow-empty", "-m", "more")
        self.changed("HEAD")

    def test_a_branch_switch_is_named(self):
        self.snapshot()
        self.git("checkout", "-q", "-b", "other")
        self.changed("branch", "other")

    def test_a_new_stash_is_named(self):
        self.snapshot()
        self.write("a.ts", "export const a = 2;\n")
        self.git("stash", "push", "-q")
        self.changed("stash")

    def test_ignored_files_are_not_seen(self):
        self.snapshot()
        self.write("out/build.js", "x\n")
        self.unchanged()

    def test_a_symlink_is_compared_by_its_target_and_never_read(self):
        outside = Path(self.tmp.name) / "secret"
        outside.write_text("one\n", encoding="utf-8")
        try:
            os.symlink(str(outside), str(self.repo / "link"))
        except (OSError, NotImplementedError):
            self.skipTest("no symlinks here")
        self.snapshot()
        outside.write_text("two\n", encoding="utf-8")
        self.unchanged()

    def test_a_snapshot_inside_the_repository_is_refused(self):
        for target in (self.repo / "state.json", self.repo / ".git" / "state.json"):
            with self.subTest(target=target.name):
                out = self.run_guard("snapshot", "--out", str(target))
                self.assertEqual(out.returncode, 2)
                self.assertFalse(target.exists())

    def test_a_missing_or_broken_snapshot_is_an_error_not_a_pass(self):
        self.assertEqual(self.run_guard("check", str(self.state)).returncode, 2)
        self.state.write_text("{}", encoding="utf-8")
        self.assertEqual(self.run_guard("check", str(self.state)).returncode, 2)


class WiringTests(unittest.TestCase):
    def step(self, n: int) -> str:
        text = COMMAND.read_text(encoding="utf-8")
        return flat(text[text.index("\n%d. " % n):text.index("\n%d. " % (n + 1))])

    def test_the_command_records_before_running_and_compares_before_returning(self):
        first = self.step(3)
        self.assertLess(first.index("repo_guard.py snapshot"), first.index("Run the checks"))
        last = self.step(7)
        self.assertLess(last.index("repo_guard.py check"), last.index("git checkout <branch>"))
        self.assertIn("never revert", last)

    def test_the_skill_says_the_same(self):
        text = flat(SKILL.read_text(encoding="utf-8"))
        for phrase in ("repo_guard.py snapshot", "repo_guard.py check", "never revert"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_the_readme_says_what_it_cannot_see(self):
        readme = flat(README.read_text(encoding="utf-8"))
        for phrase in ("repo_guard.py", "ignored files", "outside the repository", "on GitHub", "does not block"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, readme)


class NestTests(unittest.TestCase):
    def test_nothing_promises_nestjs(self):
        for path in (SKILL, PLUGIN / "plugin.json", README, COMMAND):
            with self.subTest(path=path.name):
                self.assertNotIn("nestjs", path.read_text(encoding="utf-8").lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
