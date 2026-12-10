#!/usr/bin/env python3
"""plugins/_shared/lib/pgconn.py: the connection string from the environment or the project's .env (#234)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "_shared" / "lib"))
import pgconn  # noqa: E402

VAR = pgconn.ENV_VAR


def git_init(path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(path)], check=True)


class ProjectRootTest(unittest.TestCase):
    def test_the_git_top_level_from_a_subfolder(self):
        with tempfile.TemporaryDirectory() as tmp:
            top = Path(tmp).resolve()
            git_init(top)
            (top / "a" / "b").mkdir(parents=True)
            self.assertEqual(pgconn.project_root(top / "a" / "b"), top)

    def test_the_working_directory_outside_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = Path(tmp).resolve()
            self.assertEqual(pgconn.project_root(here, env={"GIT_CEILING_DIRECTORIES": str(here.parent)}), here)


class ReadDotenvTest(unittest.TestCase):
    def read(self, text: bytes) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_bytes(text)
            return pgconn.read_dotenv(path)

    def test_forms(self):
        values = self.read(b"# comment\n\nA=1\nexport B=two\nC='three # kept'\nD=\"four\"\r\nE=five # note\nnot a line\n")
        self.assertEqual(values, {"A": "1", "B": "two", "C": "three # kept", "D": "four", "E": "five"})

    def test_missing_file_is_empty(self):
        self.assertEqual(pgconn.read_dotenv(Path(tempfile.gettempdir()) / "no-such-dir-234" / ".env"), {})


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        git_init(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_nothing_set(self):
        self.assertEqual(pgconn.resolve(env={}, cwd=self.root), (None, None))

    def test_from_the_project_env_file_in_a_subfolder(self):
        (self.root / ".env").write_text("OTHER=x\n%s=postgresql://u:p@h/db\n" % VAR)
        (self.root / "sub").mkdir()
        self.assertEqual(pgconn.resolve(env={}, cwd=self.root / "sub"),
                         ("postgresql://u:p@h/db", str(self.root / ".env")))

    def test_the_environment_wins(self):
        (self.root / ".env").write_text("%s=postgresql://u:p@file/db\n" % VAR)
        self.assertEqual(pgconn.resolve(env={VAR: "postgresql://u:p@env/db"}, cwd=self.root),
                         ("postgresql://u:p@env/db", "environment"))

    def test_an_empty_value_is_unset(self):
        (self.root / ".env").write_text("%s=\n" % VAR)
        self.assertEqual(pgconn.resolve(env={VAR: ""}, cwd=self.root), (None, None))


class WriteDotenvTest(unittest.TestCase):
    def test_creates_it_readable_by_the_user_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            self.assertTrue(pgconn.set_dotenv(path, VAR, "postgresql://u:p@h/db"))
            self.assertEqual(pgconn.read_dotenv(path), {VAR: "postgresql://u:p@h/db"})
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_replaces_only_its_line_and_keeps_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_bytes(b"A=1\r\n# keep me\n%s=old\nB='two'\n" % VAR.encode())
            pgconn.set_dotenv(path, VAR, "postgresql://u:p@h/db")
            self.assertEqual(path.read_bytes(),
                             b"A=1\r\n# keep me\n%s=postgresql://u:p@h/db\nB='two'\n" % VAR.encode())

    def test_appends_when_absent_and_reports_no_change_on_the_same_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("A=1")  # no final newline
            pgconn.set_dotenv(path, VAR, "postgresql://u:p@h/db")
            self.assertEqual(path.read_text(), "A=1\n%s=postgresql://u:p@h/db\n" % VAR)
            self.assertFalse(pgconn.set_dotenv(path, VAR, "postgresql://u:p@h/db"))

    def test_a_value_with_a_hash_is_quoted_and_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            pgconn.set_dotenv(path, VAR, "postgresql://u:p@h/db?options=a #b")
            self.assertEqual(pgconn.read_dotenv(path)[VAR], "postgresql://u:p@h/db?options=a #b")


class GitignoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        git_init(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_creates_the_gitignore(self):
        self.assertTrue(pgconn.ensure_ignored(self.root, ".env"))
        self.assertEqual((self.root / ".gitignore").read_text(), ".env\n")

    def test_appends_once(self):
        (self.root / ".gitignore").write_text("node_modules")
        self.assertTrue(pgconn.ensure_ignored(self.root, ".env"))
        self.assertFalse(pgconn.ensure_ignored(self.root, ".env"))
        self.assertEqual((self.root / ".gitignore").read_text(), "node_modules\n.env\n")

    def test_a_pattern_that_already_ignores_it_is_enough(self):
        (self.root / ".gitignore").write_text(".env*\n")
        self.assertFalse(pgconn.ensure_ignored(self.root, ".env"))
        self.assertEqual((self.root / ".gitignore").read_text(), ".env*\n")


class ConnectionTest(unittest.TestCase):
    def test_remote_host_gets_tls_and_channel_binding(self):
        self.assertEqual(pgconn.connection("postgresql://u:p@db.example.com/x", env={}),
                         "postgresql://u:p@db.example.com/x?sslmode=require&channel_binding=require")

    def test_named_sslmode_is_kept(self):
        uri = "postgresql://u:p@db.example.com/x?sslmode=verify-full"
        self.assertEqual(pgconn.connection(uri, env={}), uri)

    def test_local_host_is_left_alone(self):
        uri = "postgresql://u:p@localhost:5432/x"
        self.assertEqual(pgconn.connection(uri, env={}), uri)

    def test_not_postgres_is_refused_without_quoting_it(self):
        with self.assertRaises(pgconn.DatabaseError) as caught:
            pgconn.connection("mysql://u:s3cret@h/x", env={})
        self.assertNotIn("s3cret", str(caught.exception))


class RedactTest(unittest.TestCase):
    def test_encoded_and_decoded_password_are_hidden(self):
        uri = "postgresql://u:p%40ss@h/db"
        text = pgconn.redact("failed for %s with p@ss and p%%40ss" % uri, uri)
        self.assertNotIn("p@ss", text)
        self.assertNotIn("p%40ss", text)
        self.assertIn("***", text)


if __name__ == "__main__":
    unittest.main()
