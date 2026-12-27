#!/usr/bin/env python3
"""tools/bootstrap/install_from_db.py against a real Postgres: it installs plugin-maintainer's newest release,
a second run changes nothing, a tampered release is refused, a failing login hides the string, and the installed
plugin-maintainer then installs the rest.

Runs when AI_AGENCY_PG_TEST_URI names a Postgres server and a login that may create databases, and psycopg is
importable; otherwise every test is skipped. With AI_AGENCY_PG_TEST_REQUIRED set, as in CI's database job, a
skip is a failure. Each test gets a database of its own and a home folder of its own, outside any git repository.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tools" / "bootstrap" / "install_from_db.py"
SHARED = ROOT / "plugins" / "_shared" / "skills"
PGMIGRATE = SHARED / "postgres-layer" / "scripts" / "pgmigrate.py"
MIGRATIONS = SHARED / "registry" / "migrations"
PLACEMENTS = [{"component": "__bundle__", "dest": "~/.claude/skills/{plugin}", "mode": "bundle"}]

SERVER_URI = os.environ.get("AI_AGENCY_PG_TEST_URI")
REQUIRED = bool(os.environ.get("AI_AGENCY_PG_TEST_REQUIRED"))


def why_not():
    if not SERVER_URI:
        return "AI_AGENCY_PG_TEST_URI is not set"
    try:
        import psycopg  # noqa: F401
    except ImportError:
        return "psycopg is not installed"
    return None


REASON = why_not()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree(folder: Path):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


class PreconditionTests(unittest.TestCase):
    def test_the_database_tests_are_not_silently_skipped_where_required(self):
        if REQUIRED:
            self.assertIsNone(REASON)


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class BootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = Path(tempfile.mkdtemp())
        # the driver's environment, as pg_setup makes it: its probe imports psycopg through PYTHONPATH, so it
        # finds the driver this test runs with and installs nothing
        venv.create(str(cls.shared / "data" / "ai-agency" / "postgres" / "venv"), with_pip=False)
        dist = cls.shared / "dist"
        done = subprocess.run([sys.executable, "-m", "tools.apkit", "build", "--plugin", "plugin-maintainer",
                               "--target", "claude-code", "--dist-dir", str(dist)], cwd=str(ROOT),
                              capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stdout + done.stderr
        cls.bundle = dist / "claude-code" / "plugin-maintainer"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(str(cls.shared), ignore_errors=True)

    def setUp(self):
        import psycopg
        self.name = "pmboot_test_" + secrets.token_hex(4)
        self.admin = psycopg.connect(SERVER_URI, autocommit=True)
        self.addCleanup(self.admin.close)
        self.admin.execute("CREATE DATABASE %s" % self.name)
        self.addCleanup(lambda: self.admin.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % self.name))
        parts = urlsplit(SERVER_URI)
        self.uri = urlunsplit((parts.scheme, parts.netloc, "/" + self.name, parts.query, ""))
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = self.root / "home"
        self.skills = self.home / ".claude" / "skills"
        self.home.mkdir()
        (self.root / "cwd").mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_")}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home), XDG_CONFIG_HOME=str(self.root / "config"),
                        XDG_DATA_HOME=str(self.shared / "data"), AI_AGENCY_PG_URI=self.uri,
                        PYTHONPATH=os.environ.get("PYTHONPATH", ""))
        done = subprocess.run([sys.executable, str(PGMIGRATE), "--schema", "registry", "--migrations",
                               str(MIGRATIONS)], capture_output=True, text=True, env=self.env,
                              stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.db = psycopg.connect(self.uri, autocommit=True)
        self.addCleanup(self.db.close)

    def publish(self, plugin, files):
        """files: {path: (executable, bytes)}, plugin.json included. The release's id."""
        from psycopg.types.json import Jsonb
        version = json.loads(files[".claude-plugin/plugin.json"][1])["version"]
        digest = hashlib.sha256()
        for path in sorted(files):
            digest.update(json.dumps([path, sha(files[path][1]), files[path][0]]).encode("utf-8") + b"\n")
        release = self.db.execute(
            "INSERT INTO registry.release (plugin, version, target, source_commit, content_hash, placements, "
            "file_count) VALUES (%s, %s, 'claude-code', %s, %s, %s, %s) RETURNING id",
            (plugin, version, "c" * 40, digest.hexdigest(), Jsonb(PLACEMENTS), len(files))).fetchone()[0]
        for path, (executable, data) in files.items():
            try:
                body = data.decode("utf-8")
            except UnicodeDecodeError:
                body = None
            self.db.execute("INSERT INTO registry.release_file (release, path, sha256, executable, content, body) "
                            "VALUES (%s, %s, %s, %s, %s, %s)", (release, path, sha(data), executable, data, body))
        return release

    def publish_maintainer(self):
        files = {path: (os.access(str(self.bundle / path), os.X_OK) and os.name != "nt", data)
                 for path, data in tree(self.bundle).items() if not path.endswith(".pyc")}
        return self.publish("plugin-maintainer", files)

    def publish_other(self):
        return self.publish("beta", {".claude-plugin/plugin.json": (False, b'{"name": "beta", "version": "2.0.0"}'),
                                     "b.txt": (False, b"beta\n")})

    def bootstrap(self, **env):
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=str(self.root / "cwd"), capture_output=True,
                              text=True, encoding="utf-8", env=dict(self.env, **env), stdin=subprocess.DEVNULL,
                              timeout=300)

    def test_it_installs_plugin_maintainer_then_a_second_run_changes_nothing(self):
        release = self.publish_maintainer()
        self.publish_other()
        done = self.bootstrap()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("Installed plugin-maintainer", done.stdout)
        self.assertIn("(release %d, from ccccccc)" % release, done.stdout)
        self.assertIn("/plugin-maintainer:check --from-db", done.stdout)
        self.assertEqual(sorted(p.name for p in self.skills.iterdir()), ["plugin-maintainer"])
        stored = {path: bytes(data) for path, data in self.db.execute(
            "SELECT path, content FROM registry.release_file WHERE release = %s", (release,)).fetchall()}
        self.assertEqual(tree(self.skills / "plugin-maintainer"), stored)

        stamps = {p: p.stat().st_mtime_ns for p in self.home.rglob("*")}
        again = self.bootstrap()
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("is installed already and identical", again.stdout)
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.home.rglob("*")}, stamps)

    def test_the_installed_plugin_maintainer_installs_the_rest(self):
        self.publish_maintainer()
        self.publish_other()
        self.assertEqual(self.bootstrap().returncode, 0)
        check = self.skills / "plugin-maintainer" / "skills" / "plugin-freshness" / "scripts" / "check.py"
        done = subprocess.run([sys.executable, str(check), "--from-db", "--update"], cwd=str(self.root / "cwd"),
                              capture_output=True, text=True, encoding="utf-8", env=self.env,
                              stdin=subprocess.DEVNULL, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("Installed: beta 2.0.0.", done.stdout)
        self.assertEqual(tree(self.skills / "beta")["b.txt"], b"beta\n")

    def test_a_tampered_release_is_refused_and_nothing_is_written(self):
        release = self.publish_maintainer()
        self.db.execute("UPDATE registry.release_file SET content = %s WHERE release = %s AND path = "
                        "'.claude-plugin/plugin.json'", (b"{}", release))
        done = self.bootstrap()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("Refused plugin-maintainer: the stored bytes of .claude-plugin/plugin.json do not match its "
                      "SHA-256. Nothing was written.", done.stdout)
        self.assertFalse(self.skills.exists() and any(self.skills.iterdir()))

    def test_no_release_of_plugin_maintainer_says_so(self):
        self.publish_other()
        done = self.bootstrap()
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("the database holds no release of plugin-maintainer", done.stdout)
        self.assertFalse(self.skills.exists() and any(self.skills.iterdir()))

    def wrong_uri(self):
        parts = urlsplit(SERVER_URI)
        return urlunsplit((parts.scheme, "someone:pa55-s3cr3t@%s" % parts.netloc.rsplit("@", 1)[-1],
                           "/" + self.name, parts.query, ""))

    def assertQuiet(self, done):
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(done.stdout.count("Not done:"), 1, done.stdout)
        self.assertNotIn("pa55-s3cr3t", done.stdout + done.stderr)
        self.assertNotIn("postgresql://", done.stdout + done.stderr)
        self.assertNotIn("run setup", done.stdout)
        self.assertFalse(self.skills.exists() and any(self.skills.iterdir()))

    def test_a_refused_string_from_the_environment_says_to_fix_or_unset_it(self):
        self.publish_maintainer()
        done = self.bootstrap(AI_AGENCY_PG_URI=self.wrong_uri())
        self.assertQuiet(done)
        self.assertIn("refused the login: fix or unset AI_AGENCY_PG_URI", done.stdout)
        self.assertIn('`python "%s" --connect`' % SCRIPT, done.stdout)

    def test_a_refused_saved_string_names_connect_which_replaces_it(self):
        self.publish_maintainer()
        saved = self.root / "config" / "ai-agency" / "postgres.json"
        saved.parent.mkdir(parents=True)
        saved.write_text(json.dumps({"uri": self.wrong_uri()}), encoding="utf-8")
        env = {k: v for k, v in self.env.items() if k != "AI_AGENCY_PG_URI"}
        done = subprocess.run([sys.executable, str(SCRIPT)], cwd=str(self.root / "cwd"), capture_output=True,
                              text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL, timeout=300)
        self.assertQuiet(done)
        self.assertIn("refused the login: run `python \"%s\" --connect` in your own terminal" % SCRIPT, done.stdout)

        # --connect with a terminal: the hidden prompt gets the right string, which replaces the saved one
        namespace = {"__name__": "bootstrap_under_test", "__file__": str(SCRIPT)}
        exec(compile(SCRIPT.read_text(encoding="utf-8"), str(SCRIPT), "exec"), namespace)
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        namespace["unpack"](folder)
        import pg_setup
        out = io.StringIO()
        with mock.patch.object(pg_setup, "interactive", lambda stream=None: True), \
                mock.patch.object(pg_setup, "_hidden", lambda prompt: self.wrong_uri()), \
                mock.patch.dict(os.environ, env, clear=True), redirect_stdout(out):
            code = namespace["main"](["--connect"], env)
        self.assertEqual(code, 2, out.getvalue())
        self.assertIn("that database refused the login: check you copied the whole current string from the Neon "
                      "console, and run `python \"%s\" --connect` again" % SCRIPT, out.getvalue())
        self.assertNotIn("pa55-s3cr3t", out.getvalue())
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8")), {"uri": self.wrong_uri()})  # kept as it was
        out = io.StringIO()
        with mock.patch.object(pg_setup, "interactive", lambda stream=None: True), \
                mock.patch.object(pg_setup, "_hidden", lambda prompt: self.uri), \
                mock.patch.dict(os.environ, env, clear=True), redirect_stdout(out):
            code = namespace["main"](["--connect"], env)
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("Installed plugin-maintainer", out.getvalue())
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8"))["uri"].split("?")[0], self.uri.split("?")[0])
        self.assertNotIn("pa55-s3cr3t", saved.read_text(encoding="utf-8"))

    def test_a_login_that_fails_never_prints_the_string(self):
        self.publish_maintainer()
        parts = urlsplit(SERVER_URI)
        wrong = urlunsplit((parts.scheme, "someone:pa55-s3cr3t@%s" % parts.netloc.rsplit("@", 1)[-1],
                            "/" + self.name, parts.query, ""))
        done = self.bootstrap(AI_AGENCY_PG_URI=wrong)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("Not done: "), done.stdout)
        self.assertIn("refused the login", done.stdout)
        self.assertEqual(done.stdout.count("Not done:"), 1, done.stdout)  # it stops there, and reads no release
        self.assertNotIn("pa55-s3cr3t", done.stdout + done.stderr)
        self.assertNotIn("postgresql://", done.stdout + done.stderr)
        self.assertFalse(self.skills.exists() and any(self.skills.iterdir()))


if __name__ == "__main__":
    unittest.main()
