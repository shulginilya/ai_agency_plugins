#!/usr/bin/env python3
"""The shared postgres-layer skill (#253): one Postgres layer any plugin can borrow, reading nothing of any
other plugin's."""

from __future__ import annotations

import importlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import _helpers  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "_shared" / "skills" / "postgres-layer" / "scripts"
SECRET = "s3cr3t-pa55"
URI = "postgresql://captain:%s@ep-x.eu-central-1.aws.neon.tech/neondb" % SECRET

sys.path.insert(0, str(SCRIPTS))
import jsonschema_lite  # noqa: E402
import pg_setup  # noqa: E402
import pgconfig  # noqa: E402
import pgmigrate  # noqa: E402


def isolated_env(root: Path, **extra) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_")}
    env["XDG_CONFIG_HOME"] = str(root / "config")
    env["XDG_DATA_HOME"] = str(root / "data")
    env.update(extra)
    return env


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = isolated_env(self.root)

    def write(self, path: Path, data) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


class ConnectionSourceTests(Temp):
    def test_paths_are_the_layers_own(self):
        self.assertEqual(pgconfig.config_path(self.env), self.root / "config" / "ai-agency" / "postgres.json")
        self.assertEqual(pgconfig.venv_dir(self.env), self.root / "data" / "ai-agency" / "postgres" / "venv")
        self.assertEqual(pgconfig.config_path({"HOME": str(self.root / "x")}),
                         Path.home() / ".config" / "ai-agency" / "postgres.json")

    def test_the_variable_wins_then_the_saved_string(self):
        self.write(pgconfig.config_path(self.env), {"uri": "postgresql://h/saved"})
        env = dict(self.env, AI_AGENCY_PG_URI="postgresql://h/var")
        self.assertEqual((pgconfig.uri(env), pgconfig.source(env)), ("postgresql://h/var", "AI_AGENCY_PG_URI"))
        self.assertEqual((pgconfig.uri(self.env), pgconfig.source(self.env)),
                         ("postgresql://h/saved", str(pgconfig.config_path(self.env))))
        self.assertEqual(pgconfig.uri(dict(self.env, AI_AGENCY_PG_URI="")), "postgresql://h/saved")

    def test_no_other_plugins_string_is_ever_read(self):
        self.write(self.root / "config" / "ai-agency" / "memory.json", {"uri": "postgresql://h/memory"})
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://h/memory_var")
        self.assertIsNone(pgconfig.uri(env))
        self.assertIsNone(pgconfig.source(env))

    def test_the_layer_names_no_other_plugins_files(self):
        for path in SCRIPTS.glob("*.py"):
            text = path.read_text(encoding="utf-8").lower()
            for name in ("memory.json", "memory/venv", "ai_agency_memory", "memory-keeping"):
                self.assertNotIn(name, text, path.name)

    def test_a_corrupt_file_is_an_error_that_does_not_quote_it(self):
        for text in ('{"uri": "' + URI, '["' + URI + '"]', json.dumps({"uri": 5})):
            with self.subTest(text=text[:20]):
                self.write(pgconfig.config_path(self.env), text)
                with self.assertRaises(pgconfig.ConfigError) as caught:
                    pgconfig.uri(self.env)
                self.assertNotIn(SECRET, str(caught.exception))

    def test_save_is_readable_by_the_user_only(self):
        pgconfig.save({"uri": URI}, self.env)
        self.assertEqual(pgconfig.uri(self.env), URI)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(pgconfig.config_path(self.env).stat().st_mode), 0o600)


class DriverTests(Temp):
    def test_the_driver_setup_installed_becomes_importable_in_both_layouts(self):
        for layout in (("lib", "python3.99", "site-packages"), ("Lib", "site-packages")):
            with self.subTest(layout=layout[0]), tempfile.TemporaryDirectory() as tmp:
                env = isolated_env(Path(tmp))
                packages = pgconfig.venv_dir(env).joinpath(*layout)
                packages.mkdir(parents=True)
                (packages / "pg_fake_driver.py").write_text("VALUE = 7\n", encoding="utf-8")
                before = list(sys.path)
                try:
                    pgconfig.add_driver_path(env)
                    self.assertEqual(importlib.import_module("pg_fake_driver").VALUE, 7)
                finally:
                    sys.path[:] = before
                    sys.modules.pop("pg_fake_driver", None)
                    importlib.invalidate_caches()

    def test_the_driver_is_installed_once(self):
        calls, wanted, state = [], pg_setup.pinned_driver(), {"installed": False}

        def run(cmd, input=None, timeout=60):
            calls.append(cmd)
            if "-c" in cmd:
                return (0, wanted) if state["installed"] else (1, "No module named psycopg")
            if "pip" in cmd:
                state["installed"] = True
            return 0, ""

        self.assertTrue(pg_setup.ensure_driver(self.env, run=run, log=lambda *_: None))
        self.assertTrue(any("venv" in c and str(pgconfig.venv_dir(self.env)) in c for c in calls), calls)
        self.assertTrue(any("pip" in c and str(pg_setup.REQUIREMENTS) in c for c in calls), calls)
        python = pgconfig.python_in(pgconfig.venv_dir(self.env))
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text("", encoding="utf-8")
        calls.clear()
        self.assertFalse(pg_setup.ensure_driver(self.env, run=run, log=lambda *_: None))
        self.assertEqual(len(calls), 1)  # the probe only


class TerminalTests(unittest.TestCase):
    def test_the_null_device_is_not_a_terminal(self):
        with open(os.devnull, "r") as null:
            self.assertFalse(pg_setup.interactive(null))

    def test_on_windows_only_a_real_console_counts(self):
        tty = mock.Mock()
        tty.isatty.return_value = True
        with mock.patch.object(pg_setup.os, "name", "nt"):
            with mock.patch.object(pg_setup, "_console", return_value=False):
                self.assertFalse(pg_setup.interactive(tty))
            with mock.patch.object(pg_setup, "_console", return_value=True):
                self.assertTrue(pg_setup.interactive(tty))
            # a stream whose fileno() is no real handle (a test double, a redirected stream): never an error
            with mock.patch.object(pg_setup, "_console", side_effect=TypeError("no handle")):
                self.assertFalse(pg_setup.interactive(tty))

    def test_elsewhere_isatty_decides(self):
        tty = mock.Mock()
        tty.isatty.return_value = True
        with mock.patch.object(pg_setup.os, "name", "posix"):
            self.assertTrue(pg_setup.interactive(tty))
        tty.isatty.return_value = False
        self.assertFalse(pg_setup.interactive(tty))


class HardeningTests(unittest.TestCase):
    def test_a_remote_host_gets_tls_and_channel_binding_required(self):
        self.assertEqual(pgconfig.connection("postgresql://u:p@ep-x.neon.tech/db", {}),
                         "postgresql://u:p@ep-x.neon.tech/db?sslmode=require&channel_binding=require")

    def test_a_local_database_and_a_named_sslmode_are_kept(self):
        for kept in ("postgresql://u:p@localhost/db", "postgresql:///db",
                     "postgresql://u:p@ep-x.neon.tech/db?sslmode=verify-full"):
            self.assertEqual(pgconfig.connection(kept, {}), kept)

    def test_a_string_read_two_ways_is_refused_without_quoting_it(self):
        for bad in ("postgresql://u:p#%s@h/db" % SECRET, "postgresql://u:p?%s@h/db" % SECRET,
                    "host=h password=%s" % SECRET, "mysql://u:%s@h/db" % SECRET):
            with self.assertRaises(pgconfig.ConfigError) as caught:
                pgconfig.connection(bad, {})
            self.assertNotIn(SECRET, str(caught.exception))

    def test_redact_removes_the_password_wherever_it_is_quoted(self):
        uri = "postgresql://me:ab%%zz%s@host/db" % SECRET
        self.assertNotIn(SECRET, pgconfig.redact('invalid percent-encoded token: "ab%%zz%s"' % SECRET, uri))
        self.assertNotIn(SECRET, pgconfig.redact("could not connect to %s" % URI))


class SetupTests(Temp):
    def run_setup(self, env, *args):
        started = time.monotonic()
        done = subprocess.run([sys.executable, str(SCRIPTS / "pg_setup.py"), *args], capture_output=True,
                              text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        return done, time.monotonic() - started

    def test_without_a_terminal_it_stops_at_once_with_the_route_and_never_prompts(self):
        result, took = self.run_setup(self.env, "--no-driver")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertLess(took, 30)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("outside Claude Code", result.stderr)
        self.assertIn("! python", result.stderr)
        self.assertNotIn("settings.json", result.stdout + result.stderr)
        self.assertFalse(pgconfig.config_path(self.env).exists())

    def test_a_refused_login_saves_nothing_and_shows_no_password(self):
        tool = pg_setup.PgSetup(self.env, check=lambda uri: "auth", log=lambda *_: None)
        with self.assertRaises(pg_setup.SetupError) as caught:
            tool.connect(URI)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertFalse(pgconfig.config_path(self.env).exists())

    def test_a_working_login_is_tested_hardened_and_saved(self):
        seen = []
        tool = pg_setup.PgSetup(self.env, check=lambda uri: seen.append(uri) or "ok", log=lambda *_: None)
        self.assertTrue(tool.connect(URI))
        self.assertEqual(seen, [URI + "?sslmode=require&channel_binding=require"])
        self.assertEqual(pgconfig.uri(self.env), seen[0])

    def test_a_string_already_found_is_tested_and_nothing_is_asked(self):
        env = dict(self.env, AI_AGENCY_PG_URI=URI)
        asked = []
        tool = pg_setup.PgSetup(env, check=lambda uri: "ok", log=lambda *_: None)
        self.assertFalse(tool.run(ask=lambda: asked.append(1) or URI, driver=False))
        self.assertEqual(asked, [])
        self.assertFalse(pgconfig.config_path(env).exists())

    def test_migrate_without_a_string_names_the_variable(self):
        lines = []
        self.assertEqual(pgmigrate.run("registry", self.root, self.env, log=lines.append), 1)
        self.assertEqual(lines, [pgmigrate.NO_CONNECTION])


class MigrationFileTests(Temp):
    def test_a_schema_name_a_plugin_may_not_own_is_refused(self):
        for bad in ("public", "Registry", "1x", "a-b", "x; DROP", "", "pg_catalog"):
            with self.assertRaises(pgmigrate.Refused):
                pgmigrate.schema_name(bad)
        self.assertEqual(pgmigrate.schema_name("registry"), "registry")

    def test_files_must_be_numbered(self):
        self.write(self.root / "0001_init.sql", "CREATE SCHEMA IF NOT EXISTS x;")
        self.assertEqual([m[0] for m in pgmigrate.migrations(self.root)], ["0001"])
        self.write(self.root / "init.sql", "CREATE SCHEMA x;")
        with self.assertRaises(pgmigrate.Refused):
            pgmigrate.migrations(self.root)

    def test_outside_lists_what_reaches_beyond_the_schema(self):
        good = ("CREATE TABLE IF NOT EXISTS registry.a (id text PRIMARY KEY,\n"
                "  b text REFERENCES registry.b (id) ON DELETE CASCADE);\n"
                "CREATE INDEX IF NOT EXISTS a_b ON registry.a (b);\n")
        self.assertEqual(pgmigrate.outside(good, "registry"), [])
        for bad in ("CREATE TABLE memories (id text);", "CREATE TABLE public.x (id text);",
                    "DROP TABLE registry.a;", "SET search_path TO registry;", "DELETE FROM registry.a;",
                    "CREATE INDEX i ON other.a (b);"):
            self.assertTrue(pgmigrate.outside(bad, "registry"), bad)


class ValidatorTests(unittest.TestCase):
    SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "Thing", "type": "object",
              "additionalProperties": False, "required": ["name", "roles"],
              "properties": {"name": {"type": "string", "pattern": "^[a-z]+(-[a-z]+)*$", "maxLength": 8},
                             "kind": {"enum": ["a", "b"]}, "count": {"type": "integer"},
                             "on": {"type": "boolean"},
                             "roles": {"type": "array", "items": {"type": "object", "required": ["member"],
                                                                  "properties": {"member": {"type": "string"}}}}}}

    def test_a_valid_record_passes(self):
        self.assertEqual(jsonschema_lite.errors(self.SCHEMA, {"name": "ab-c", "roles": [{"member": "x"}],
                                                              "kind": "a", "count": 2, "on": False}), [])

    def test_each_problem_names_its_path(self):
        self.assertEqual(jsonschema_lite.errors(self.SCHEMA, {"name": "ab", "roles": [{}]}),
                         ["/roles/0/member: required"])
        self.assertEqual(jsonschema_lite.errors(self.SCHEMA, {"roles": [], "x": 1}),
                         ["/name: required", "/x: not allowed"])
        self.assertEqual(jsonschema_lite.errors(self.SCHEMA, {"name": 3, "roles": "r"}),
                         ["/name: expected a string", "/roles: expected an array"])
        self.assertEqual(jsonschema_lite.errors(self.SCHEMA, {"name": "a", "roles": [], "count": True,
                                                              "kind": "z"}),
                         ["/count: expected an integer", '/kind: not one of "a", "b"'])
        self.assertEqual(jsonschema_lite.errors(self.SCHEMA, ["x"]), [": expected an object"])

    def test_patterns_end_at_the_end_of_the_string_as_in_ecma_262(self):
        self.assertTrue(jsonschema_lite.errors(self.SCHEMA, {"name": "ab\n", "roles": []}))
        self.assertTrue(jsonschema_lite.errors(self.SCHEMA, {"name": "abcdefghi", "roles": []}))

    def test_an_unknown_keyword_is_an_error_not_a_pass(self):
        with self.assertRaises(ValueError):
            jsonschema_lite.errors({"type": "string", "format": "email"}, "x")

    def test_validate_raises_with_every_problem(self):
        with self.assertRaises(jsonschema_lite.Invalid) as caught:
            jsonschema_lite.validate(self.SCHEMA, {})
        self.assertIn("/name: required", str(caught.exception))
        self.assertIn("/roles: required", str(caught.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
