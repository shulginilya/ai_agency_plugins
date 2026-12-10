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
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "_shared" / "lib"))
import pgconn  # noqa: E402

VAR = pgconn.ENV_VAR


def isolated_git(test: unittest.TestCase) -> None:
    """Keep the user's global git config and excludes (which may already ignore .env) out of a test."""
    home = tempfile.TemporaryDirectory()
    test.addCleanup(home.cleanup)
    patcher = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "XDG_CONFIG_HOME": home.name,
                                           "HOME": home.name})
    patcher.start()
    test.addCleanup(patcher.stop)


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

    def test_a_quoted_value_with_a_comment_after_it(self):
        values = self.read(b"A=\"postgresql://u:p@localhost/db\" # local\nB='x' # y\n")
        self.assertEqual(values, {"A": "postgresql://u:p@localhost/db", "B": "x"})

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

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_an_existing_open_file_is_private_before_the_password_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("A=1\n")
            os.chmod(str(path), 0o644)
            modes = []
            real_fdopen = os.fdopen

            def spy(descriptor, *args, **kwargs):
                modes.append(stat.S_IMODE(os.fstat(descriptor).st_mode))
                return real_fdopen(descriptor, *args, **kwargs)

            with mock.patch.object(pgconn.os, "fdopen", spy):
                pgconn.set_dotenv(path, VAR, "postgresql://u:p@h/db")
            self.assertEqual(modes, [0o600], "never written while readable by others")

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_a_reader_that_opened_the_file_before_never_sees_the_password(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("A=1\n")
            os.chmod(str(path), 0o644)
            with open(str(path)) as early:
                pgconn.set_dotenv(path, VAR, "postgresql://u:s3cret@h/db")
                self.assertNotIn("s3cret", early.read())
            self.assertIn("s3cret", path.read_text())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    @unittest.skipIf(os.name == "nt", "symlinks need privileges on Windows")
    def test_a_symlinked_env_file_is_refused_and_its_target_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "elsewhere.txt"
            target.write_text("A=1\n")
            link = Path(tmp) / ".env"
            link.symlink_to(target)
            with self.assertRaisesRegex(pgconn.DatabaseError, "link"):
                pgconn.set_dotenv(link, VAR, "postgresql://u:s3cret@h/db")
            self.assertEqual(target.read_text(), "A=1\n")

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "POSIX, not root")
    def test_a_file_that_cannot_be_written_is_a_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text("A=1\n")
            os.chmod(tmp, 0o500)
            try:
                with self.assertRaisesRegex(pgconn.DatabaseError, "could not be written"):
                    pgconn.set_dotenv(path, VAR, "postgresql://u:p@h/db")
            finally:
                os.chmod(tmp, 0o700)

    def test_a_value_with_a_hash_is_quoted_and_reads_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            pgconn.set_dotenv(path, VAR, "postgresql://u:p@h/db?options=a #b")
            self.assertEqual(pgconn.read_dotenv(path)[VAR], "postgresql://u:p@h/db?options=a #b")


class GitignoreTest(unittest.TestCase):
    def setUp(self):
        isolated_git(self)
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

    def test_without_git_it_still_writes_the_gitignore(self):
        def no_git(*args, **kwargs):
            raise FileNotFoundError("git")

        with mock.patch.object(pgconn.subprocess, "run", no_git):
            self.assertTrue(pgconn.ensure_ignored(self.root, ".env"))
        self.assertEqual((self.root / ".gitignore").read_text(), ".env\n")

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


class InstallDriverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = {"XDG_DATA_HOME": self.tmp.name}
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def runner(self, answers):
        def run(cmd, timeout):
            self.calls.append(cmd)
            for needle, answer in answers:
                if needle in " ".join(cmd):
                    return answer
            return (0, "")
        return run

    def test_an_installed_driver_is_left_alone(self):
        python = pgconn.python_in(pgconn.venv_dir(self.env))
        python.parent.mkdir(parents=True)
        python.write_text("")
        run = self.runner([("import psycopg", (0, pgconn.DRIVER_VERSION))])
        self.assertFalse(pgconn.install_driver(env=self.env, run=run))
        self.assertEqual(len(self.calls), 1, "only the probe ran: %r" % self.calls)

    def test_a_fresh_machine_gets_the_venv_and_the_pinned_driver(self):
        run = self.runner([("import psycopg", (0, pgconn.DRIVER_VERSION))])
        self.assertTrue(pgconn.install_driver(env=self.env, run=run))
        joined = [" ".join(c) for c in self.calls]
        self.assertTrue(any("-m venv --clear" in c for c in joined), joined)
        self.assertTrue(any("pip install" in c and pgconn.DRIVER in c for c in joined), joined)

    def test_a_python_without_venv_support_says_what_to_install(self):
        run = self.runner([("-m venv", (1, "The virtual environment was not created: ensurepip is not available"))])
        with self.assertRaisesRegex(pgconn.DatabaseError, "python3-venv"):
            pgconn.install_driver(env=self.env, run=run)

    def test_a_pip_failure_never_shows_a_password(self):
        run = self.runner([("pip install", (1, "error: could not reach postgresql://u:s3cret@h/x"))])
        with self.assertRaises(pgconn.DatabaseError) as caught:
            pgconn.install_driver(env=self.env, run=run)
        self.assertNotIn("s3cret", str(caught.exception))


class RedactTest(unittest.TestCase):
    def test_the_client_key_passphrase_is_hidden(self):
        uri = "postgresql://u:pw@h/db?sslpassword=KEYPASS"
        self.assertNotIn("KEYPASS", pgconn.redact(uri, uri))

    def test_encoded_and_decoded_password_are_hidden(self):
        uri = "postgresql://u:p%40ss@h/db"
        text = pgconn.redact("failed for %s with p@ss and p%%40ss" % uri, uri)
        self.assertNotIn("p@ss", text)
        self.assertNotIn("p%40ss", text)
        self.assertIn("***", text)


if __name__ == "__main__":
    unittest.main()
