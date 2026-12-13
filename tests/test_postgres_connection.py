#!/usr/bin/env python3
"""The shared postgres-connection skill (#250): one Postgres layer that memory, the registry and any other
plugin borrow, so none depends on another being installed."""

from __future__ import annotations

import importlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _helpers  # noqa: F401
from tools.apkit.build import build
from tools.apkit.model import load_plugin
from tools.apkit.targets import load_targets

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins" / "_shared" / "skills" / "postgres-connection"
SCRIPTS = SKILL / "scripts"
BORROWERS = ("memory",)  # the plugins that list postgres-connection in shared_skills
SECRET = "s3cr3t-pa55"
URI = "postgresql://captain:%s@ep-x.eu-central-1.aws.neon.tech/neondb" % SECRET

sys.path.insert(0, str(SCRIPTS))
import pgconfig  # noqa: E402
import pg_setup  # noqa: E402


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


class WhereTests(Temp):
    def test_paths_are_neutral_and_the_old_memory_ones_are_kept_as_fallbacks(self):
        self.assertEqual(pgconfig.config_path(self.env), self.root / "config" / "ai-agency" / "postgres.json")
        self.assertEqual(pgconfig.legacy_config_path(self.env), self.root / "config" / "ai-agency" / "memory.json")
        self.assertEqual(pgconfig.venv_dir(self.env), self.root / "data" / "ai-agency" / "postgres" / "venv")
        self.assertEqual(pgconfig.legacy_venv_dir(self.env), self.root / "data" / "ai-agency" / "memory" / "venv")
        home = {"HOME": str(self.root / "elsewhere")}
        self.assertEqual(pgconfig.config_path(home), Path.home() / ".config" / "ai-agency" / "postgres.json")


class ResolutionTests(Temp):
    def sources(self):
        self.write(pgconfig.config_path(self.env), {"uri": "postgresql://h/from_postgres_json"})
        self.write(pgconfig.legacy_config_path(self.env), {"uri": "postgresql://h/from_memory_json"})
        return dict(self.env, AI_AGENCY_PG_URI="postgresql://h/from_pg_var",
                    AI_AGENCY_MEMORY_URI="postgresql://h/from_memory_var")

    def test_the_first_source_wins_in_order(self):
        env = self.sources()
        self.assertEqual(pgconfig.uri(env), "postgresql://h/from_pg_var")
        self.assertEqual(pgconfig.source(env), "AI_AGENCY_PG_URI")
        del env["AI_AGENCY_PG_URI"]
        self.assertEqual(pgconfig.uri(env), "postgresql://h/from_memory_var")
        self.assertEqual(pgconfig.source(env), "AI_AGENCY_MEMORY_URI")
        del env["AI_AGENCY_MEMORY_URI"]
        self.assertEqual(pgconfig.uri(env), "postgresql://h/from_postgres_json")
        self.assertEqual(pgconfig.source(env), str(pgconfig.config_path(env)))
        pgconfig.config_path(env).unlink()
        self.assertEqual(pgconfig.uri(env), "postgresql://h/from_memory_json")
        self.assertEqual(pgconfig.source(env), str(pgconfig.legacy_config_path(env)))
        pgconfig.legacy_config_path(env).unlink()
        self.assertIsNone(pgconfig.uri(env))
        self.assertIsNone(pgconfig.source(env))

    def test_an_empty_variable_counts_as_unset(self):
        env = self.sources()
        env["AI_AGENCY_PG_URI"] = ""
        self.assertEqual(pgconfig.uri(env), "postgresql://h/from_memory_var")

    def test_given_names_the_variable_that_is_set(self):
        self.assertIsNone(pgconfig.given(self.env))
        self.assertEqual(pgconfig.given(dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://h/d")),
                         ("AI_AGENCY_MEMORY_URI", "postgresql://h/d"))

    def test_a_corrupt_file_is_an_error_that_does_not_quote_it(self):
        for text in ('{"uri": "' + URI, '["' + URI + '"]', json.dumps({"uri": 5})):
            with self.subTest(text=text[:20]):
                self.write(pgconfig.config_path(self.env), text)
                with self.assertRaises(pgconfig.ConfigError) as caught:
                    pgconfig.uri(self.env)
                self.assertNotIn(SECRET, str(caught.exception))

    def test_save_writes_postgres_json_readable_by_the_user_only_and_leaves_memory_json(self):
        self.write(pgconfig.legacy_config_path(self.env), {"uri": "postgresql://h/old"})
        pgconfig.save({"uri": URI}, self.env)
        self.assertEqual(pgconfig.uri(self.env), URI)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(pgconfig.config_path(self.env).stat().st_mode), 0o600)
        self.assertEqual(json.loads(pgconfig.legacy_config_path(self.env).read_text())["uri"], "postgresql://h/old")


class DriverTests(Temp):
    def test_the_driver_is_found_in_the_shared_or_the_old_memory_environment(self):
        for venv in (pgconfig.venv_dir, pgconfig.legacy_venv_dir):
            for layout in (("lib", "python3.99", "site-packages"), ("Lib", "site-packages")):
                with self.subTest(venv=venv.__name__, layout=layout[0]), tempfile.TemporaryDirectory() as tmp:
                    env = isolated_env(Path(tmp))
                    packages = venv(env).joinpath(*layout)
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

    def test_the_driver_is_installed_once_into_the_shared_environment(self):
        calls = []
        wanted = pg_setup.pinned_driver()
        installed = {"done": False}

        def run(cmd, input=None, timeout=60):
            calls.append(cmd)
            if "-c" in cmd:
                return (0, wanted) if installed["done"] else (1, "No module named psycopg")
            if "pip" in cmd:
                installed["done"] = True
            return 0, ""

        self.assertTrue(pg_setup.ensure_driver(self.env, run=run, log=lambda *_: None))
        venv = str(pgconfig.venv_dir(self.env))
        self.assertTrue(any("venv" in c and venv in c for c in calls), calls)
        self.assertTrue(any("pip" in c and str(pg_setup.REQUIREMENTS) in c for c in calls), calls)
        calls.clear()
        pgconfig.python_in(pgconfig.venv_dir(self.env)).parent.mkdir(parents=True, exist_ok=True)
        pgconfig.python_in(pgconfig.venv_dir(self.env)).write_text("", encoding="utf-8")
        self.assertFalse(pg_setup.ensure_driver(self.env, run=run, log=lambda *_: None))
        self.assertEqual(len(calls), 1)  # the probe only


class HardeningTests(unittest.TestCase):
    def test_a_remote_host_gets_tls_and_channel_binding_required(self):
        self.assertEqual(pgconfig.connection("postgresql://u:p@ep-x.neon.tech/db", {}),
                         "postgresql://u:p@ep-x.neon.tech/db?sslmode=require&channel_binding=require")

    def test_a_local_database_and_a_named_sslmode_are_left_alone(self):
        for kept in ("postgresql://u:p@localhost/db", "postgresql:///db",
                     "postgresql://u:p@ep-x.neon.tech/db?sslmode=verify-full"):
            self.assertEqual(pgconfig.connection(kept, {}), kept)

    def test_a_string_python_and_libpq_would_read_differently_is_refused_without_quoting_it(self):
        for bad in ("postgresql://u:p#%s@h/db" % SECRET, "host=h password=%s" % SECRET):
            with self.assertRaises(pgconfig.ConfigError) as caught:
                pgconfig.connection(bad, {})
            self.assertNotIn(SECRET, str(caught.exception))

    def test_redact_removes_the_password_wherever_it_is_quoted(self):
        uri = "postgresql://me:ab%%zz%s@host/db" % SECRET
        self.assertNotIn(SECRET, pgconfig.redact('invalid percent-encoded token: "ab%%zz%s"' % SECRET, uri))
        self.assertNotIn(SECRET, pgconfig.redact("could not connect to %s" % URI))


class SetupCommandTests(Temp):
    def run_setup(self, env, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "pg_setup.py"), *args], capture_output=True,
                              text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)

    def test_without_a_terminal_it_stops_with_the_outside_terminal_route_and_never_prompts(self):
        result = self.run_setup(self.env, "--no-driver")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("outside Claude Code", result.stderr)
        self.assertIn("! python", result.stderr)
        self.assertNotIn("settings.json", result.stdout + result.stderr)
        self.assertFalse(pgconfig.config_path(self.env).exists())

    def test_the_null_device_is_not_a_terminal_on_any_platform(self):
        # Windows' NUL says isatty(); a prompt there would wait on the console for ever
        with open(os.devnull, "r") as null:
            self.assertFalse(pg_setup.interactive(null))

    def test_a_refused_login_saves_nothing_and_prints_no_password(self):
        tool = pg_setup.PgSetup(self.env, check=lambda uri: "auth", log=lambda *_: None)
        with self.assertRaises(pg_setup.SetupError) as caught:
            tool.connect(URI)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertFalse(pgconfig.config_path(self.env).exists())

    def test_a_working_login_is_saved(self):
        seen = []
        tool = pg_setup.PgSetup(self.env, check=lambda uri: seen.append(uri) or "ok", log=lambda *_: None)
        self.assertTrue(tool.connect(URI))
        self.assertEqual(seen, [URI + "?sslmode=require&channel_binding=require"])  # tested hardened
        self.assertEqual(pgconfig.uri(self.env), seen[0])

    def test_a_string_already_resolved_is_used_and_nothing_is_asked(self):
        env = dict(self.env, AI_AGENCY_PG_URI=URI)
        asked = []
        tool = pg_setup.PgSetup(env, check=lambda uri: "ok", log=lambda *_: None)
        self.assertFalse(tool.run(ask=lambda: asked.append(1) or URI, driver=False))
        self.assertEqual(asked, [])
        self.assertFalse(pgconfig.config_path(env).exists())


class OneCopyTests(unittest.TestCase):
    def test_no_plugin_keeps_its_own_connection_or_redaction(self):
        own = re.compile(r"^def (connection|redact|_hosts)\(", re.MULTILINE)
        found = []
        for path in sorted((ROOT / "plugins").rglob("*.py")):
            if SKILL in path.parents or "__pycache__" in path.parts:
                continue
            if own.search(path.read_text(encoding="utf-8")):
                found.append(str(path.relative_to(ROOT)))
        self.assertEqual(found, [])


class BundleTests(unittest.TestCase):
    def test_each_borrower_ships_the_skill_and_works_without_the_repository(self):
        target = {t.id: t for t in load_targets(ROOT / "targets")}["claude-code"]
        with tempfile.TemporaryDirectory() as tmp:
            for name in BORROWERS:
                plugin = load_plugin(ROOT / "plugins" / name)
                self.assertIn("postgres-connection", [s.name for s in plugin.skills], name)
                build(plugin, target, Path(tmp) / "dist")
                alone = Path(tmp) / "alone" / name
                shutil.copytree(str(Path(tmp) / "dist" / "claude-code" / name), str(alone))
                self.assertTrue((alone / "skills" / "postgres-connection" / "scripts" / "pgconfig.py").is_file())
                probe = ("import sys; sys.path.insert(0, %r); import memconfig, pgconfig; "
                         "assert memconfig.pgconfig is pgconfig; print(pgconfig.__file__)"
                         % str(alone / "skills" / "memory-keeping" / "scripts"))
                done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                                      cwd=str(alone), timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertTrue(Path(done.stdout.strip()).resolve().is_relative_to(alone.resolve())
                                if sys.version_info >= (3, 9) else True, done.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
