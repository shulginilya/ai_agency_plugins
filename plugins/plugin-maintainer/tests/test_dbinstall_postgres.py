#!/usr/bin/env python3
"""check.py --from-db against a real Postgres: the release reads, the install, the refusal, and a second run.

Runs when AI_AGENCY_PG_TEST_URI names a Postgres server and a login that may create databases, and psycopg is
importable; otherwise every test is skipped. With AI_AGENCY_PG_TEST_REQUIRED set, as in CI's database job, a
skip is a failure. Each test gets a database of its own, with the registry's migrations applied, and a home
folder of its own, outside any git repository.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

PLUGIN = Path(__file__).resolve().parent.parent
SHARED = PLUGIN.parent / "_shared" / "skills"
CHECK = SHARED / "plugin-freshness" / "scripts" / "check.py"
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


class PreconditionTests(unittest.TestCase):
    def test_the_database_tests_are_not_silently_skipped_where_required(self):
        if REQUIRED:
            self.assertIsNone(REASON)


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class FromDatabaseTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.name = "pmaint_test_" + secrets.token_hex(4)
        self.admin = psycopg.connect(SERVER_URI, autocommit=True)
        self.addCleanup(self.admin.close)
        self.admin.execute("CREATE DATABASE %s" % self.name)
        self.addCleanup(lambda: self.admin.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % self.name))
        parts = urlsplit(SERVER_URI)
        self.uri = urlunsplit((parts.scheme, parts.netloc, "/" + self.name, parts.query, ""))
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.skills = self.root / "home" / ".claude" / "skills"
        self.skills.mkdir(parents=True)
        (self.root / "plugins").mkdir()  # an ai_agency_plugins folder with no .env
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_")}
        self.env.update(HOME=str(self.root / "home"), USERPROFILE=str(self.root / "home"),
                        XDG_CONFIG_HOME=str(self.root / "config"), XDG_DATA_HOME=str(self.root / "data"),
                        AI_AGENCY_PLUGINS_DIR=str(self.root / "plugins"), AI_AGENCY_PG_URI=self.uri,
                        PYTHONPATH=os.environ.get("PYTHONPATH", ""))
        done = subprocess.run([sys.executable, str(PGMIGRATE), "--schema", "registry", "--migrations",
                               str(MIGRATIONS)], capture_output=True, text=True, env=self.env,
                              stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.db = psycopg.connect(self.uri, autocommit=True)
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO registry.role (name, title) VALUES ('developer', 'Developer')")
        self.db.execute("INSERT INTO registry.member (name, role) VALUES ('alpha', 'developer')")
        self.db.execute("INSERT INTO registry.crew (name) VALUES ('default')")
        self.db.execute("INSERT INTO registry.crew_member (crew, role, member) VALUES ('default', 'developer', 'alpha')")

    def publish(self, plugin, version, files):
        """files: {path: (executable, bytes)}; a plugin.json with the version is added. The release's id."""
        files = dict(files)
        files[".claude-plugin/plugin.json"] = (False, json.dumps({"name": plugin, "version": version}).encode())
        digest = hashlib.sha256()
        for path in sorted(files):
            digest.update(json.dumps([path, sha(files[path][1]), files[path][0]]).encode("utf-8") + b"\n")
        from psycopg.types.json import Jsonb
        release = self.db.execute(
            "INSERT INTO registry.release (plugin, version, target, source_commit, content_hash, placements, "
            "file_count) VALUES (%s, %s, 'claude-code', %s, %s, %s, %s) RETURNING id",
            (plugin, version, "b" * 40, digest.hexdigest(), Jsonb(PLACEMENTS), len(files))).fetchone()[0]
        for path, (executable, data) in files.items():
            self.db.execute("INSERT INTO registry.release_file (release, path, sha256, executable, content, body) "
                            "VALUES (%s, %s, %s, %s, %s, %s)",
                            (release, path, sha(data), executable, data, data.decode("utf-8")))
        return release

    def check(self, *args):
        return subprocess.run([sys.executable, str(CHECK), "--from-db", *args], cwd=str(self.root),
                              capture_output=True, text=True, encoding="utf-8", env=self.env,
                              stdin=subprocess.DEVNULL, timeout=120)

    def tree(self, folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    def test_install_from_the_newest_releases_then_a_second_run_changes_nothing(self):
        self.publish("alpha", "1.0.0", {"skills/a/SKILL.md": (False, b"old alpha\n")})
        self.publish("alpha", "1.1.0", {"skills/a/SKILL.md": (False, b"alpha\n"),
                                        "skills/a/scripts/run.py": (True, b"print(1)\n")})
        self.publish("beta", "2.0.0", {"b.txt": (False, b"beta\n")})
        (self.skills / "beta").mkdir()
        (self.skills / "beta" / "b.txt").write_bytes(b"stale\n")

        report = self.check()
        self.assertEqual(report.returncode, 1, report.stdout + report.stderr)
        self.assertIn("| alpha | yes: Developer | - | 1.1.0 | - | not installed |", report.stdout)
        self.assertIn("| beta | no | ? | 2.0.0 | differs | stale |", report.stdout)
        self.assertEqual(self.tree(self.skills / "beta"), {"b.txt": b"stale\n"})

        update = self.check("--update")
        self.assertEqual(update.returncode, 0, update.stdout + update.stderr)
        self.assertIn("Updated: beta 2.0.0.", update.stdout)
        self.assertIn("Installed: alpha 1.1.0.", update.stdout)
        self.assertIn("All 2 installed up to date.", update.stdout.split("After the update:")[1])
        self.assertEqual(self.tree(self.skills / "alpha"), {
            ".claude-plugin/plugin.json": json.dumps({"name": "alpha", "version": "1.1.0"}).encode(),
            "skills/a/SKILL.md": b"alpha\n", "skills/a/scripts/run.py": b"print(1)\n"})
        if os.name != "nt":
            self.assertTrue(os.access(str(self.skills / "alpha" / "skills" / "a" / "scripts" / "run.py"), os.X_OK))

        stamps = {p: p.stat().st_mtime_ns for p in self.skills.rglob("*")}
        again = self.check("--update")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertNotIn("Updated:", again.stdout)
        self.assertNotIn("Installed:", again.stdout)
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.skills.rglob("*")}, stamps)

    def test_a_release_whose_bytes_do_not_match_their_hash_is_refused(self):
        self.publish("alpha", "1.0.0", {"a.txt": (False, b"good\n")})
        bad = self.publish("beta", "2.0.0", {"b.txt": (False, b"good\n")})
        self.db.execute("UPDATE registry.release_file SET content = %s WHERE release = %s AND path = 'b.txt'",
                        (b"evil\n", bad))
        update = self.check("--update")
        self.assertEqual(update.returncode, 1, update.stdout + update.stderr)
        self.assertIn("Failed: beta: refused release %d: the stored bytes of b.txt do not match its SHA-256; "
                      "nothing of it was written" % bad, update.stdout)
        self.assertIn("Installed: alpha 1.0.0.", update.stdout)
        self.assertFalse((self.skills / "beta").exists())

    def test_a_database_without_the_release_tables_says_so(self):
        self.db.execute("DROP VIEW IF EXISTS registry.skill_file")  # a database from before the releases had neither
        self.db.execute("DROP TABLE registry.release_file, registry.release")
        done = self.check("--update")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("Not checked: the database holds no releases yet.", done.stdout)
        self.assertNotIn(self.uri, done.stdout)
        self.assertEqual(list(self.skills.iterdir()), [])

    def test_a_connection_that_fails_never_prints_the_connection_string(self):
        parts = urlsplit(SERVER_URI)
        wrong = urlunsplit((parts.scheme, "someone:pa55-s3cr3t@%s" % parts.netloc.rsplit("@", 1)[-1],
                            "/no_such_database_" + secrets.token_hex(4), parts.query, ""))
        for uri in (wrong, "postgresql://someone:pa55-s3cr3t@127.0.0.1:1/nothing"):
            with self.subTest(uri=uri.split("@")[-1]):
                done = subprocess.run([sys.executable, str(CHECK), "--from-db", "--update"], cwd=str(self.root),
                                      capture_output=True, text=True, encoding="utf-8",
                                      env=dict(self.env, AI_AGENCY_PG_URI=uri), stdin=subprocess.DEVNULL,
                                      timeout=120)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertTrue(done.stdout.startswith("Not checked: "), done.stdout)
                self.assertNotIn("driver", done.stdout)  # it reached the connection itself
                self.assertNotIn("pa55-s3cr3t", done.stdout + done.stderr)
                self.assertNotIn("postgresql://", done.stdout + done.stderr)
                self.assertEqual(list(self.skills.iterdir()), [])

    def test_the_read_is_read_only(self):
        self.publish("alpha", "1.0.0", {"a.txt": (False, b"a\n")})
        before = self.db.execute("SELECT count(*) FROM registry.release_file").fetchone()[0]
        self.check("--update")
        self.assertEqual(self.db.execute("SELECT count(*) FROM registry.release_file").fetchone()[0], before)


if __name__ == "__main__":
    unittest.main()
