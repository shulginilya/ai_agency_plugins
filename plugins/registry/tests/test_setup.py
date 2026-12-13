#!/usr/bin/env python3
"""Setup without a database: where the connection comes from, what it says when there is none,
and what the migrations may touch (#245, AC4 and AC6)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import MIGRATIONS, SCRIPTS, isolated_env
import regconfig

SETUP = SCRIPTS / "setup_db.py"
SECRET = "s3cr3t-pa55"


def run(env, *args, stdin=subprocess.DEVNULL):
    return subprocess.run([sys.executable, str(SETUP), *args], capture_output=True, text=True, env=env,
                          stdin=stdin, timeout=60)


class ConnectionSourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_the_variable_wins(self):
        env = isolated_env(self.root, AI_AGENCY_MEMORY_URI="postgresql://u:p@h/d")
        self.assertEqual(regconfig.uri(env), "postgresql://u:p@h/d")

    def test_without_the_variable_memorys_config_file_is_used(self):
        env = isolated_env(self.root)
        path = self.root / "config" / "ai-agency" / "memory.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"uri": "postgresql://u:p@h/d"}), encoding="utf-8")
        self.assertEqual(regconfig.uri(env), "postgresql://u:p@h/d")

    def test_neither_means_none(self):
        self.assertIsNone(regconfig.uri(isolated_env(self.root)))

    def test_an_unreadable_config_file_means_none_and_never_quotes_it(self):
        env = isolated_env(self.root)
        path = self.root / "config" / "ai-agency" / "memory.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json %s" % SECRET, encoding="utf-8")
        self.assertIsNone(regconfig.uri(env))

    def test_redact_removes_the_password(self):
        text = regconfig.redact("could not connect to postgresql://me:%s@host/db" % SECRET)
        self.assertNotIn(SECRET, text)
        self.assertIn("postgresql://me:***@host/db", text)


class NoConnectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.env = isolated_env(self.root)
        self.settings = self.root / "home" / ".claude" / "settings.json"
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('{"hooks": {}}\n', encoding="utf-8")

    def test_it_stops_and_names_the_variable_without_asking(self):
        before = self.settings.stat().st_mtime_ns
        result = run(self.env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("AI_AGENCY_MEMORY_URI", result.stdout)
        self.assertIn("/memory:setup", result.stdout)
        self.assertNotIn("settings.json", result.stdout)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), '{"hooks": {}}\n')
        self.assertEqual(self.settings.stat().st_mtime_ns, before)

    def test_an_unreachable_database_is_reported_without_the_password(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://me:%s@127.0.0.1:1/db" % SECRET)
        result = run(env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn(SECRET, result.stdout + result.stderr)


STATEMENT_TARGET = re.compile(
    r"\b(?:SCHEMA(?:\s+IF\s+NOT\s+EXISTS)?|TABLE(?:\s+IF\s+NOT\s+EXISTS)?|REFERENCES|"
    r"INDEX(?:\s+IF\s+NOT\s+EXISTS)?\s+\w+\s+ON)\s+([\w.\"]+)", re.IGNORECASE)


class MigrationFileTests(unittest.TestCase):
    def files(self):
        found = sorted(MIGRATIONS.glob("*.sql"))
        self.assertTrue(found)
        return found

    def test_file_names_are_numbered_in_order(self):
        names = [path.name for path in self.files()]
        for index, name in enumerate(names, 1):
            self.assertRegex(name, r"^%04d_[a-z0-9_]+\.sql$" % index)

    def test_every_statement_writes_only_inside_the_registry_schema(self):
        for path in self.files():
            for statement in regconfig.statements(path.read_text(encoding="utf-8")):
                with self.subTest(file=path.name, statement=statement[:60]):
                    self.assertNotRegex(statement, r"(?i)\b(DROP|TRUNCATE|(?<!ON )DELETE|search_path)\b")
                    self.assertRegex(statement, r"(?i)^(CREATE|COMMENT)\b")
                    targets = STATEMENT_TARGET.findall(statement)
                    self.assertTrue(targets)
                    for target in targets:
                        self.assertTrue(target == "registry" or target.startswith("registry."), target)

    def test_statements_split_on_semicolons_at_line_end_only(self):
        self.assertEqual(regconfig.statements("CREATE A;\n-- note; here\nCREATE B\n  (x);\n\n"),
                         ["CREATE A", "CREATE B\n  (x)"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
