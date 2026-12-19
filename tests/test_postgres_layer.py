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


class EnvFileTests(Temp):
    """The string set in the one .env at the ai_agency_plugins root (#259) is the one the layer uses."""

    def setUp(self):
        super().setUp()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = dict(self.env, AI_AGENCY_PLUGINS_DIR=str(self.repo))
        self.dotenv = self.repo / ".env"

    def test_the_dotenv_string_wins_over_the_variable_and_the_saved_one(self):
        self.write(self.dotenv, "AI_AGENCY_PG_URI=postgresql://h/dotenv\n")
        self.write(pgconfig.config_path(self.env), {"uri": "postgresql://h/saved"})
        env = dict(self.env, AI_AGENCY_PG_URI="postgresql://h/var")
        self.assertEqual((pgconfig.uri(env), pgconfig.source(env)), ("postgresql://h/dotenv", str(self.dotenv)))
        self.assertEqual(pgconfig.given(env), "postgresql://h/dotenv")

    def test_an_empty_or_missing_key_falls_back_and_no_other_key_is_read(self):
        self.write(pgconfig.config_path(self.env), {"uri": "postgresql://h/saved"})
        for text in ("AI_AGENCY_PG_URI=\n", "AI_AGENCY_MEMORY_URI=postgresql://h/memory\n"):
            with self.subTest(text=text):
                self.write(self.dotenv, text)
                self.assertEqual(pgconfig.uri(self.env), "postgresql://h/saved")

    def test_setup_uses_the_dotenv_string_and_asks_nothing(self):
        self.write(self.dotenv, "AI_AGENCY_PG_URI=%s\n" % URI)
        asked, seen, lines = [], [], []
        tool = pg_setup.PgSetup(self.env, check=lambda uri: seen.append(uri) or "ok", log=lines.append)
        self.assertFalse(tool.run(ask=lambda: asked.append(1) or URI, driver=False))
        self.assertEqual(asked, [])
        self.assertEqual(seen, [URI + "?sslmode=require&channel_binding=require"])
        self.assertFalse(pgconfig.config_path(self.env).exists())

    def test_a_new_string_is_saved_in_the_dotenv_not_the_config(self):
        lines = []
        tool = pg_setup.PgSetup(self.env, check=lambda uri: "ok", log=lines.append)
        self.assertTrue(tool.connect(URI))
        self.assertIn("AI_AGENCY_PG_URI=", self.dotenv.read_text(encoding="utf-8"))
        self.assertEqual(pgconfig.uri(self.env), URI + "?sslmode=require&channel_binding=require")
        self.assertFalse(pgconfig.config_path(self.env).exists())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.dotenv.stat().st_mode), 0o600)
        self.assertNotIn(SECRET, " ".join(lines))
        self.assertIn(str(self.dotenv), " ".join(lines))

    def test_connect_with_the_variable_set_saves_to_the_dotenv_which_wins(self):
        env = dict(self.env, AI_AGENCY_PG_URI="postgresql://h/var")
        tool = pg_setup.PgSetup(env, check=lambda uri: "ok", log=lambda *_: None)
        self.assertTrue(tool.run(ask=lambda: URI, connect=True, driver=False))
        self.assertEqual(pgconfig.uri(env), URI + "?sslmode=require&channel_binding=require")

    def test_with_no_plugins_folder_the_string_goes_to_the_config_as_before(self):
        env = {k: v for k, v in self.env.items() if k != "AI_AGENCY_PLUGINS_DIR"}
        tool = pg_setup.PgSetup(env, check=lambda uri: "ok", log=lambda *_: None)
        self.assertTrue(tool.connect(URI))
        self.assertTrue(pgconfig.config_path(env).exists())
        self.assertFalse(self.dotenv.exists())
        with self.assertRaises(pg_setup.SetupError):
            pg_setup.PgSetup(dict(env, AI_AGENCY_PG_URI=URI)).run(ask=lambda: URI, connect=True, driver=False)

    def test_migrate_finds_the_dotenv_string(self):
        self.write(self.dotenv, "AI_AGENCY_PG_URI=%s\n" % URI)
        lines = []
        pgmigrate.run("registry", self.root, self.env, log=lines.append)
        self.assertNotIn(pgmigrate.NO_CONNECTION, lines)

    def test_a_committed_dotenv_is_refused_with_a_message_and_left_alone(self):
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(self.repo)]
        self.write(self.dotenv, "OTHER=1\n")
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(git + ["add", ".env"], check=True)
        subprocess.run(git + ["commit", "-qm", "x"], check=True)
        tool = pg_setup.PgSetup(self.env, check=lambda uri: "ok", log=lambda *_: None)
        with self.assertRaises(pg_setup.SetupError) as caught:
            tool.connect(URI)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertEqual(self.dotenv.read_text(encoding="utf-8"), "OTHER=1\n")

    def test_with_no_plugins_folder_the_route_names_the_config_file(self):
        env = {k: v for k, v in self.env.items() if k != "AI_AGENCY_PLUGINS_DIR"}
        done = subprocess.run([sys.executable, str(SCRIPTS / "pg_setup.py"), "--no-driver"], capture_output=True,
                              text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn(str(pgconfig.config_path(env)), done.stderr)
        self.assertNotIn("--plugins-dir", done.stderr)

    def test_setup_names_the_plugins_folder_and_refuses_one_that_is_not_there(self):
        env = {k: v for k, v in self.env.items() if k != "AI_AGENCY_PLUGINS_DIR"}
        done = subprocess.run([sys.executable, str(SCRIPTS / "pg_setup.py"), "--no-driver", "--plugins-dir",
                               str(self.repo)], capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn('--plugins-dir "%s"' % self.repo.resolve(), done.stderr)
        self.assertIn(str(self.repo.resolve() / ".env"), done.stderr)
        done = subprocess.run([sys.executable, str(SCRIPTS / "pg_setup.py"), "--no-driver", "--plugins-dir",
                               str(self.root / "gone")], capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertIn("is not a folder", done.stderr)
        self.assertNotIn("Traceback", done.stderr)


class BorrowerTests(unittest.TestCase):
    def test_every_plugin_that_borrows_the_layer_also_carries_project_env(self):
        for manifest in (ROOT / "plugins").glob("*/plugin.json"):
            skills = json.loads(manifest.read_text(encoding="utf-8")).get("shared_skills") or []
            if "postgres-layer" in skills:
                self.assertIn("project-env", skills, manifest.parent.name)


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
                current = "%s %d.%d" % ((wanted,) + sys.version_info[:2])
                return (0, current) if state["installed"] else (1, "No module named psycopg")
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

    def test_a_driver_built_for_another_python_is_rebuilt(self):
        python = pgconfig.python_in(pgconfig.venv_dir(self.env))
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text("", encoding="utf-8")
        here = "%d.%d" % sys.version_info[:2]
        other = "3.8" if here != "3.8" else "3.7"
        wanted, calls, state = pg_setup.pinned_driver(), [], {"python": other}

        def run(cmd, input=None, timeout=60):
            calls.append(cmd)
            if "-c" in cmd:
                return 0, "%s %s" % (wanted, state["python"])
            if "pip" in cmd:
                state["python"] = here
            return 0, ""

        self.assertTrue(pg_setup.ensure_driver(self.env, run=run, log=lambda *_: None))
        self.assertTrue(any("venv" in c for c in calls), calls)
        calls.clear()
        self.assertFalse(pg_setup.ensure_driver(self.env, run=run, log=lambda *_: None))
        self.assertEqual(len(calls), 1)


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

    def test_a_raw_at_or_slash_in_the_password_is_refused_without_quoting_it(self):
        for bad in ("postgresql://u:pX@ssw0rd%s@ep-x.neon.tech/db" % SECRET,
                    "postgresql://u:ab/%s@ep-x.neon.tech/db" % SECRET, "postgresql://u@x:%s@localhost/db" % SECRET):
            with self.assertRaises(pgconfig.ConfigError, msg=bad) as caught:
                pgconfig.connection(bad, {})
            self.assertNotIn(SECRET, str(caught.exception))
        self.assertTrue(pgconfig.connection("postgresql://u:p%40ss%2Fw@ep-x.neon.tech/db", {}))  # encoded: fine

    def test_libpq_is_always_given_a_string_it_reads_as_a_uri(self):
        # else it reads the string as "key=value" settings and quotes its first word, with part of the password
        for given in ("POSTGRESQL://u:a b@localhost/db", " postgresql://u:a b@localhost/db\n"):
            self.assertEqual(pgconfig.connection(given, {}), "postgresql://u:a b@localhost/db")
        self.assertEqual(pgconfig.connection("Postgres://u:p@h/db?sslmode=require", {}),
                         "postgres://u:p@h/db?sslmode=require")
        for bad in ("postgresql:/u:%s b@localhost/db", "postgresql:u:%s b@localhost/db",
                    "postgresql://u:a%%zz\t%s@localhost/db", "postgresql://u:a\n%s@localhost/db",
                    "postgresql://u:a\x00%s@localhost/db", "postgresql://u:a\r%s@localhost/db",
                    "postgresql://u:a\x0b%s@localhost/db"):
            with self.subTest(bad=bad), self.assertRaises(pgconfig.ConfigError) as caught:
                pgconfig.connection(bad % SECRET, {})
            self.assertNotIn(SECRET, str(caught.exception))

    def test_a_percent_that_is_no_escape_is_refused_without_quoting_it(self):
        # libpq quotes such a word back, and a string cut off before its @host has no password redact() knows
        for bad in ("postgresql://owner:%%zz%s", "postgresql://owner:%%zz%s@localhost/db", "postgresql://u:%%2%s",
                    "postgresql://u:p@h/%%00%s", "postgresql://u:p@h/db?password=%%zz%s", "postgresql://u:p%s%%"):
            with self.subTest(bad=bad), self.assertRaises(pgconfig.ConfigError) as caught:
                pgconfig.connection(bad % ("x" + SECRET), {})
            self.assertNotIn(SECRET, str(caught.exception))
            self.assertIn("%25", str(caught.exception))
        self.assertTrue(pgconfig.connection("postgresql://u:p%25%2f%2F@localhost/db", {}))

    def test_a_port_that_is_not_a_number_is_refused_without_quoting_it(self):
        # a string cut off before its @host: the password is where the port goes, and libpq quotes a bad port
        for bad in ("postgresql://localhost:%s", "postgresql://owner:%s/db", "postgresql://u:p@h:%s/db",
                    "postgresql://u:p@a:1,b:%s/db", "postgresql://u:p@[::1]:%s/db", "postgresql://u:p@[::1]%s/db"):
            with self.subTest(bad=bad), self.assertRaises(pgconfig.ConfigError) as caught:
                pgconfig.connection(bad % SECRET, {})
            self.assertNotIn(SECRET, str(caught.exception))
        for good in ("postgresql://u:p@localhost:5432/db", "postgresql://u:p@localhost:/db", "postgresql://[::1]:5432/db",
                     "postgresql://[::1]/db", "postgresql://localhost:1,127.0.0.1:2/db"):
            self.assertEqual(pgconfig.connection(good, {}), good)

    def test_a_setting_or_port_libpq_would_quote_back_is_refused(self):
        # a raw & or ? in the password, or a string cut off before its @host whose password is all digits
        for bad in ("postgresql://u@localhost/db?password=ab&%s", "postgresql://owner:54?%s",
                    "postgresql://u:p@h/db?password=ab=%s", "postgresql://localhost:94837261?user=%s",
                    "postgresql://localhost:0?user=%s", "postgresql://localhost:65536?user=%s",
                    "postgresql://localhost:100000?user=%s"):
            with self.subTest(bad=bad), self.assertRaises(pgconfig.ConfigError) as caught:
                pgconfig.connection(bad % SECRET, {})
            for part in (SECRET, "94837261"):
                self.assertNotIn(part, str(caught.exception))
        self.assertTrue(pgconfig.connection("postgresql://u:p@localhost:65535/db?a=1&&b=", {}))

    def test_the_settings_are_added_to_the_string_as_it_is_written(self):
        tls = "sslmode=require&channel_binding=require"
        for given, expected in (("postgresql:///db?host=ep.neon.tech&user=u", "postgresql:///db?host=ep.neon.tech&user=u&" + tls),
                                ("postgresql://?host=ep.neon.tech", "postgresql://?host=ep.neon.tech&" + tls),
                                ("postgresql://u:p@h/db?", "postgresql://u:p@h/db?" + tls),
                                ("postgresql://u:p@h/db?sslmode=&a=x+y", "postgresql://u:p@h/db?a=x+y&" + tls)):
            with self.subTest(given=given):
                self.assertEqual(pgconfig.connection(given, {}), expected)

    def test_a_local_host_in_capitals_is_still_local(self):
        for local in ("postgresql://u:p@LOCALHOST/db", "postgresql://u:p@LocalHost:5432/db"):
            self.assertEqual(pgconfig.connection(local, {}), local)

    def test_redact_removes_the_password_wherever_it_is_quoted(self):
        uri = "postgresql://me:ab%%zz%s@host/db" % SECRET
        self.assertNotIn(SECRET, pgconfig.redact('invalid percent-encoded token: "ab%%zz%s"' % SECRET, uri))
        self.assertNotIn(SECRET, pgconfig.redact("could not connect to %s" % URI))

    def test_redact_removes_the_setting_the_driver_refuses(self):
        # libpq names it, and a raw & in a password makes the rest of the password such a name
        for text in ('invalid URI query parameter: "%s"', 'invalid URI query parameter: "a"b%s"'):
            self.assertEqual(pgconfig.redact(text % SECRET + "\nmore", URI), "invalid URI query parameter: ***\nmore")
        # or its value, whole or one part of a list, as written or decoded; other quoted words are kept
        uri = "postgresql://u@h/db?password=ab&port=%s&require_auth=md5,!x%%22y%s&b=" % (SECRET, SECRET)
        for text, kept in (('invalid integer value "%s" for "port"' % SECRET, 'invalid integer value "***" for "port"'),
                           ("bad value: '%s'" % SECRET, "bad value: '***'"), ('is "x%%22y%s"' % SECRET, 'is "***"'),
                           ('value: "md5,!x"y%s"' % SECRET, 'value: "***"'), ('role "me" and ""', 'role "me" and ""')):
            self.assertEqual(pgconfig.redact(text, uri), kept)

    def test_redact_removes_a_setting_the_driver_does_not_quote_as_written(self):
        for value, text, kept in (
                ("%s", "invalid argument: %s", "invalid argument: ***"),
                ("/tmp/%s", 'socket "/tmp/%s/.s.PGSQL.1"', 'socket "***/.s.PGSQL.1"'),
                ("md5,a%%22%s", 'value: "a"%s"', 'value: "***"'),
                ("md5%%2Ca%%22%s", 'value: "a"%s"', 'value: "***"'),
                ("b%%5C%s", "host 'b\\\\%s'", "host '***'"),
                ("a.invalid,b%%5C%s", "host b\\\\%s", "host ***"),
                ("/tmp/ab%%22%s", 'socket "/tmp/ab"%s/.s"', 'socket "***/.s"'),
                ("/tmp/a'b'%s", 'socket "/tmp/a\'b\'%s/.s"', 'socket "***/.s"'),
                ("a'b%%22%s", "host 'a\\'b\"%s'", "host '***'")):
            with self.subTest(value=value):
                uri = "postgresql://u@h/db?password=ab&host=" + value % SECRET
                self.assertEqual(pgconfig.redact(text % SECRET, uri), kept)
        # a short one only where it is quoted: "on" is a word of many messages
        self.assertEqual(pgconfig.redact("is abcdefgh or abcdefg", "postgresql://h/db?a=abcdefgh"), "is *** or abcdefg")
        self.assertEqual(pgconfig.redact("is abcdefg", "postgresql://h/db?a=abcdefg"), "is abcdefg")
        self.assertEqual(pgconfig.redact('connection on "on"', "postgresql://h/db?keepalives=on"), 'connection on "***"')

    def test_redact_hides_a_secret_that_shares_its_text_with_a_setting(self):
        # a password that starts with a setting's value, and a setting that starts with the password
        uri = "postgresql://u:postgres-%s@h/db?application_name=postgres" % SECRET
        for text, kept in (('bad password "postgres-%s"', 'bad password "***"'), ("bad postgres-%s!", "bad ***!")):
            self.assertEqual(pgconfig.redact(text % SECRET, uri), kept)
        uri = "postgresql://u:longpassword@h/db?host=longpassword%s" % SECRET
        self.assertEqual(pgconfig.redact("host longpassword%s" % SECRET, uri), "host ***")
        # the rest of a setting that holds the password, but not other text beside it
        uri = "postgresql://u:longpassword@h/db?options=-c%20longpasswordRest%3D1"
        self.assertEqual(pgconfig.redact('parameter "longpasswordRest"', uri), 'parameter "***"')
        self.assertEqual(pgconfig.redact('file "longpassword.txt"', uri), 'file "***.txt"')
        uri = "postgresql://u:pw1@h/db?host=/tmp/pw1Rest%2Cq"
        self.assertEqual(pgconfig.redact('in "tmp/pw1Rest" or "tmp/pw1/x"', uri), 'in "***" or "tmp/***/x"')
        # an option as the server spells it, and one inside a path
        self.assertEqual(pgconfig.redact('parameter "x7_Kq"', "postgresql://h/db?options=-c%20x7-Kq%3D1"),
                         'parameter "***"')
        self.assertEqual(pgconfig.redact('file "$libdir/plugins/%s"' % SECRET, "postgresql://h/db?options="
                                         "-c%%20local_preload_libraries%%3D%s" % SECRET), 'file "$libdir/plugins/***"')
        # a part of a setting, and a short value that holds a quote
        self.assertEqual(pgconfig.redact('unrecognized configuration parameter "%s"' % SECRET,
                                         "postgresql://u@h/db?options=-c%%20%s=1" % SECRET),
                         'unrecognized configuration parameter "***"')
        self.assertEqual(pgconfig.redact('bad "a"b"', "postgresql://h/db?x=a%22b"), 'bad "***"')

    def test_redact_hides_a_setting_cut_at_its_line_break(self):
        # the callers keep the first line of the driver's message, so the closing quote is gone with the rest
        for end in ("%0A", "%0D%0A", "%0D"):
            for value in (SECRET, "x7Kq"):
                uri = "postgresql://u@h/db?password=ab&port=%s%sb" % (value, end)
                self.assertEqual(pgconfig.redact('invalid integer value "%s' % value, uri),
                                 'invalid integer value "***"')
            uri = "postgresql://u@h/db?host=/tmp/%s%sb" % (SECRET, end)
            self.assertEqual(pgconfig.redact('socket "/tmp/%s' % SECRET, uri), 'socket "***"')
        # also where the break is not the end of the text, and a line after the first
        uri = "postgresql://h/db?port=x7Kq%0Ab9Zw"
        self.assertEqual(pgconfig.redact('bad "x7Kq\nmore', uri), 'bad "***"\nmore')
        self.assertEqual(pgconfig.redact('bad "b9Zw', uri), 'bad "***"')
        # a line with a space in it, and a short value with a quote in it
        self.assertEqual(pgconfig.redact("host abcd efgh", "postgresql://h/db?host=abcd%20efgh%0Ab"), "host ***")
        for quote, other in (("\"", "'"), ("'", '"')):
            uri = "postgresql://h/db?host=a%sb%%0Ac" % quote
            for q in (quote, other):
                self.assertEqual(pgconfig.redact("host %sa%sb\nmore" % (q, quote), uri), "host %s***%s\nmore" % (q, q))
        # what the server repeats of options= without quotes
        for text, kept in (("FATAL:  -c x7Kq requires a value", "FATAL:  -c *** requires a value"),
                           ("FATAL:  --x7Kq requires a value", "FATAL:  --*** requires a value"),
                           ("invalid command-line argument for server process: -x7Kq",
                            "invalid command-line argument for server process: ***")):
            self.assertEqual(pgconfig.redact(text, "postgresql://h/db?options=-c%20x7Kq%0Ab"), kept)
        # a backslash before the break keeps the server from ending its message there
        uri = "postgresql://h/db?options=-c%20work_mem%3Dx7Kq%5C%0Ab"
        self.assertEqual(pgconfig.redact('for parameter "work_mem": "x7Kq', uri), 'for parameter "***": "***"')
        self.assertEqual(pgconfig.redact("FATAL:  -c x7Kq", uri), "FATAL:  -c ***")
        text = 'server at "db--eu.example.com" failed: FATAL:  -c %s requires a value'
        self.assertEqual(pgconfig.redact(text % "x7Kq", uri), text % "***")
        # a short value in either quote, read as text and not as a pattern; a short password wherever it stands
        for value, text, kept in (("x7Kq", "host 'x7Kq'", "host '***'"), ("x7Kq", "host 'x7Kq", "host '***'"),
                                  ("a(b", 'host "a(b"', 'host "***"'),
                                  ("a.c", 'host "abc"', 'host "abc"')):
            self.assertEqual(pgconfig.redact(text, "postgresql://u@h/db?host=" + value), kept)
        self.assertEqual(pgconfig.redact("bad x7Kq, 'x7Kq'", "postgresql://u:x7Kq@h/db"), "bad ***, '***'")
        # a short one only where its quote opens: "on" is a word of many messages
        self.assertEqual(pgconfig.redact('the "only" one is on', "postgresql://h/db?a=on"), 'the "only" one is on')


class SetupTests(Temp):
    def run_setup(self, env, *args):
        started = time.monotonic()
        done = subprocess.run([sys.executable, str(SCRIPTS / "pg_setup.py"), *args], capture_output=True,
                              text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        return done, time.monotonic() - started

    def test_without_a_terminal_it_stops_at_once_with_the_route_and_never_prompts(self):
        result, took = self.run_setup(self.env)  # as /postgres:setup runs it: no driver installed yet
        self.assertNotIn("Installing", result.stdout + result.stderr)
        self.assertFalse(pgconfig.venv_dir(self.env).exists())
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
        asked, seen = [], []
        tool = pg_setup.PgSetup(env, check=lambda uri: seen.append(uri) or "ok", log=lambda *_: None)
        self.assertFalse(tool.run(ask=lambda: asked.append(1) or URI, driver=False))
        self.assertEqual(asked, [])
        self.assertEqual(seen, [URI + "?sslmode=require&channel_binding=require"])
        self.assertFalse(pgconfig.config_path(env).exists())
        refused = pg_setup.PgSetup(env, check=lambda uri: "auth", log=lambda *_: None)
        with self.assertRaises(pg_setup.SetupError) as caught:
            refused.run(ask=lambda: URI, driver=False)
        self.assertNotIn(SECRET, str(caught.exception))

    def test_a_driver_error_quoting_the_password_is_redacted_on_the_setup_path(self):
        quoted = 'invalid percent-encoded token: "ab%%zz%s"' % SECRET
        tool = pg_setup.PgSetup(self.env, check=lambda uri: quoted, log=lambda *_: None)
        with self.assertRaises(pg_setup.SetupError) as caught:
            tool.connect("postgresql://me:ab%%zz%s@ep-x.neon.tech/db" % SECRET)
        self.assertNotIn(SECRET, str(caught.exception))

    def test_migrate_without_a_string_names_the_variable(self):
        lines = []
        self.assertEqual(pgmigrate.run("registry", self.root, self.env, log=lines.append), 1)
        self.assertEqual(lines, [pgmigrate.NO_CONNECTION])


class MigrationFileTests(Temp):
    def test_a_schema_name_a_plugin_may_not_own_is_refused(self):
        for bad in ("public", "Registry", "1x", "a-b", "x; DROP", "", "pg_catalog", "pg_x", "registry\n"):
            with self.assertRaises(pgmigrate.Refused):
                pgmigrate.schema_name(bad)
        self.assertEqual(pgmigrate.schema_name("registry"), "registry")

    def test_files_must_be_numbered(self):
        self.write(self.root / "0001_init.sql", "CREATE SCHEMA IF NOT EXISTS x;")
        self.assertEqual([m[0] for m in pgmigrate.migrations(self.root)], ["0001"])
        self.write(self.root / "init.sql", "CREATE SCHEMA x;")
        with self.assertRaises(pgmigrate.Refused):
            pgmigrate.migrations(self.root)

    def test_line_endings_and_a_bom_do_not_change_a_checksum(self):
        text = "CREATE TABLE IF NOT EXISTS registry.a (id text);\n-- note\n"
        sums = []
        for i, raw in enumerate((text.encode(), text.replace("\n", "\r\n").encode(), b"\xef\xbb\xbf" + text.encode())):
            folder = self.root / str(i)
            folder.mkdir()
            (folder / "0001_a.sql").write_bytes(raw)
            sums.append(pgmigrate.migrations(folder)[0][2])
        self.assertEqual(len(set(sums)), 1, sums)

    def test_a_missing_migrations_folder_is_refused(self):
        with self.assertRaises(pgmigrate.Refused) as caught:
            pgmigrate.migrations(self.root / "nowhere")
        self.assertIn("nowhere", str(caught.exception))

    def test_statements_split_only_outside_quotes_and_comments(self):
        text = ("CREATE TABLE registry.a (id text DEFAULT 'a;b'); CREATE TABLE \"x;y\".b (id text);\n"
                "-- gone; really\n/* also ; gone */ CREATE FUNCTION registry.f() RETURNS int AS $f$ SELECT 1; $f$;")
        self.assertEqual(pgmigrate.statements(text), [
            "CREATE TABLE registry.a (id text DEFAULT 'a;b')", 'CREATE TABLE "x;y".b (id text)',
            "CREATE FUNCTION registry.f() RETURNS int AS $f$ SELECT 1; $f$"])

    def test_a_statement_in_a_body_starts_fresh_after_a_semicolon(self):
        # a FROM list or a JOIN before a ; says nothing about the statement after it
        body = "CREATE FUNCTION registry.f() RETURNS void LANGUAGE plpgsql AS $$ BEGIN %s END $$;"
        good = body % "PERFORM 1 FROM registry.a; RAISE NOTICE '% %', 1, 2;"
        self.assertEqual(pgmigrate.outside(good, "registry"), [])
        for bad in ("PERFORM 1 FROM registry.a JOIN registry.b ON true; CREATE INDEX i ON public.x (y);",
                    "PERFORM 1 FROM registry.a JOIN registry.b ON true; CREATE TRIGGER t BEFORE INSERT ON public.x "
                    "FOR EACH ROW EXECUTE FUNCTION registry.f();",
                    # SQL run by EXECUTE, or written as a U& string, is SQL too
                    "EXECUTE 'CREATE TABLE public.x (id int)';",
                    "EXECUTE U&'CREATE TABLE public.x (id int)';"):
            self.assertTrue(pgmigrate.outside(body % bad, "registry"), bad)
        self.assertTrue(pgmigrate.outside("CREATE FUNCTION registry.f() RETURNS int LANGUAGE sql "
                                          "AS U&'SELECT 1 FROM public.u';", "registry"))
        self.assertEqual(pgmigrate.outside(body % "EXECUTE 'INSERT INTO registry.a VALUES (1)';", "registry"), [])

    def test_round_one_gaps_are_flagged(self):
        body = "CREATE FUNCTION registry.f() RETURNS void LANGUAGE plpgsql AS $$ BEGIN %s END $$;"
        bad = [
            # a body statement that names no table but acts beyond the schema
            body % "INSERT INTO registry.a VALUES (1); ALTER ROLE app SUPERUSER;",
            body % "COPY registry.a TO PROGRAM 'id';",
            body % "SET ROLE other;",
            body % "CREATE EXTENSION dblink;",
            body % "ALTER SYSTEM SET work_mem = '1GB';",
            # another schema's function, called outside a FROM list
            "INSERT INTO registry.t SELECT public.purge();",
            "INSERT INTO registry.t VALUES (public.purge());",
            "UPDATE registry.t SET x = public.purge();",
            "CREATE TABLE registry.t (id int DEFAULT public.f());",
            # a parent table in another schema
            "CREATE TABLE registry.t PARTITION OF public.p FOR VALUES IN (1);",
            "CREATE TABLE registry.t (c int) INHERITS (public.p);",
            "CREATE TABLE registry.t (c int) INHERITS (registry.q, public.p);",
            "ALTER TABLE registry.t INHERIT public.p;",
            # SQL in an E-string or a U& string read as Postgres reads it, and in parentheses after EXECUTE
            body % "EXECUTE E'INSERT INTO registry.t SELECT \\'a'' FROM public.x WHERE \\'b'' = \\'b''';",
            body % "EXECUTE U&'INSERT INTO registry.t SELECT 1 FROM \\0070ublic.x';",
            body % "EXECUTE ('INSERT INTO public.x VALUES (1)');",
            # a JOIN before LOOP says nothing about the statement after it
            "CREATE FUNCTION registry.f() RETURNS void LANGUAGE plpgsql AS $$DECLARE r record; BEGIN FOR r IN "
            "SELECT 1 FROM registry.a JOIN registry.b ON true LOOP CREATE TRIGGER t BEFORE INSERT ON public.t FOR EACH "
            "ROW EXECUTE FUNCTION registry.g(); END LOOP; END$$;",
        ]
        for statement in bad:
            self.assertTrue(pgmigrate.outside(statement, "registry"), statement)
        good = [
            body % "INSERT INTO registry.a SELECT registry.g(); ALTER TABLE registry.a ADD COLUMN c int;",
            "CREATE TABLE registry.t (id int DEFAULT registry.f(), at timestamptz DEFAULT now());",
            "CREATE TABLE registry.t PARTITION OF registry.p FOR VALUES IN (1);",
            "CREATE TABLE registry.t (c int) INHERITS (registry.p);",
            body % "EXECUTE ('INSERT INTO registry.x VALUES (1)');",
            body % "EXECUTE E'INSERT INTO registry.t SELECT \\'a'' FROM registry.x';",
            "CREATE VIEW registry.v AS SELECT CASE WHEN true THEN 1 ELSE 2 END AS c FROM registry.a;",
        ]
        for statement in good:
            self.assertEqual(pgmigrate.outside(statement, "registry"), [], statement)

    def test_round_two_the_object_created_is_checked_and_every_decoding_counts(self):
        body = "CREATE FUNCTION registry.f() RETURNS void LANGUAGE plpgsql AS $$ BEGIN %s END $$;"
        bad = [
            # a call to the schema's own function vouches for nothing: the object created is checked
            "CREATE DOMAIN public.d AS int CHECK (registry.ok(VALUE));",
            "CREATE OR REPLACE AGGREGATE public.a(int) (SFUNC = registry.add, STYPE = int);",
            "CREATE COLLATION public.c FROM registry.base;",
            "CREATE STATISTICS public.s ON a, b FROM registry.t;",
            "ALTER DOMAIN public.d ADD CHECK (registry.ok(VALUE));",
            # each escape decoded as Postgres decodes it
            body % "EXECUTE E'INSERT INTO registry.t SELECT 1 FROM\\npublic.x';",
            body % "EXECUTE U&'INSERT INTO registry.t SELECT 1 FROM \\+000070ublic.x';",
            body % "EXECUTE 'INSERT INTO registry.t SELECT ''--'' FROM public.x';",
            # every statement a body may not hold
            body % "RESET ROLE;",
            body % "LOAD '/tmp/x.so';",
            body % "CREATE ROLE other SUPERUSER;",
            body % "CREATE CAST (int AS text) WITH INOUT;",
            # THEN and ELSE end a CASE inside a FROM list, not the list
            "INSERT INTO registry.t SELECT 1 FROM registry.a JOIN registry.b ON CASE WHEN true THEN true ELSE false "
            "END, public.c;",
        ]
        for statement in bad:
            self.assertTrue(pgmigrate.outside(statement, "registry"), statement)
        good = [
            "CREATE DOMAIN registry.d AS int CHECK (registry.ok(VALUE));",
            "ALTER TABLE registry.t ALTER COLUMN c SET STATISTICS 100;",
            body % "EXECUTE E'INSERT INTO registry.t SELECT 1 FROM \\x72egistry.x';",
            body % "EXECUTE E'INSERT INTO registry.t SELECT 1 FROM \\162egistry.x';",
        ]
        for statement in good:
            self.assertEqual(pgmigrate.outside(statement, "registry"), [], statement)

    def test_the_gaps_listed_in_262_are_closed(self):
        body = "CREATE FUNCTION registry.f() RETURNS void LANGUAGE plpgsql AS $$ BEGIN %s END $$;"
        bad = [
            # set_config does what SET does, at any level
            body % "PERFORM set_config('role', 'postgres', false);",
            body % "PERFORM SET_CONFIG('role', 'postgres', false);",
            body % "PERFORM \"set_config\"('role', 'postgres', false);",
            "INSERT INTO registry.t SELECT set_config('role', 'postgres', false);",
            # SQL that is refused as written is refused once decoded too
            body % "EXECUTE E'DR\\x4fP OWNED BY current_user CASCADE';",
            body % "EXECUTE E'TRUNC\\x41TE registry.t';",
            body % "EXECUTE U&'GR\\0041NT ALL ON registry.t TO registry.r';",
            body % "EXECUTE E'REV\\x4fKE ALL ON registry.t FROM registry.r';",
            body % "EXECUTE E'DEL\\x45TE FROM registry.t';",
            body % "EXECUTE E'ALTER FUNCTION registry.f() SET se\\x61rch_path = public';",
            # what a body may not hold
            body % "REASSIGN OWNED BY registry_owner TO other;",
            body % "DO $d$ BEGIN UPDATE public.x SET a = 1; END $d$;",
            body % "DO LANGUAGE plpgsql $d$ BEGIN UPDATE public.x SET a = 1; END $d$;",
            body % "EXECUTE U&'INSERT INTO registry.t SELECT 1 FROM !0070ublic.x' UESCAPE '!';",
            body % "EXECUTE U&'INSERT INTO registry.t SELECT 1 FROM !0070ublic.x' /* x */ uescape '!';",
            body % "EXECUTE U&'INSERT INTO registry.t SELECT 1 FROM |0070ublic.x' UESCAPE '|';",
            # a doubled escape character is that character: were it a backslash, E'' would not end there
            body % "EXECUTE U&'INSERT INTO registry.t SELECT E''!!'' FROM public.x WHERE ''a'' = ''''' UESCAPE '!';",
            body % "ALTER OPERATOR registry.=== (int, int) SET (RESTRICT = public.f);",
            body % "ALTER INDEX public.x RENAME TO y;",
            body % "ALTER INDEX IF EXISTS public.x RENAME TO y;",
            # an UPDATE wherever a statement can stand
            body % "WITH u AS (UPDATE public.x SET a = 1 RETURNING a) INSERT INTO registry.t VALUES (1);",
            body % "WITH u AS (SELECT 1) UPDATE public.x SET a = 1;",
            body % "FOR r IN UPDATE public.x SET a = 1 RETURNING a LOOP RETURN; END LOOP;",
            body % "WITH u AS MATERIALIZED (UPDATE public.x SET a = 1 RETURNING a) INSERT INTO registry.t VALUES (1);",
            body % "PERFORM 1; UPDATE public.x SET a = 1;",
            body % "<<here>> UPDATE public.x SET a = 1;",
            body % "FOR r IN EXPLAIN UPDATE public.x SET a = 1 LOOP RETURN; END LOOP;",
            body % "FOR r IN EXPLAIN ANALYZE UPDATE public.x SET a = 1 LOOP RETURN; END LOOP;",
            "CREATE RULE r AS ON INSERT TO registry.t DO ALSO (UPDATE public.users SET a = 1);",
            "CREATE RULE r AS ON INSERT TO registry.t DO INSTEAD (UPDATE public.users SET a = 1);",
            "CREATE RULE r AS ON INSERT TO registry.t DO (UPDATE public.users SET a = 1);",
            "CREATE RULE r AS ON INSERT TO registry.t DO ALSO UPDATE public.users SET a = 1;",
            body % "RETURN QUERY UPDATE public.x SET a = 1 RETURNING a;",
            "CREATE RULE r AS ON INSERT TO registry.t DO INSTEAD UPDATE public.users SET a = 1;",
            "CREATE RULE r AS ON INSERT TO registry.t DO UPDATE ONLY public.users SET a = 1;",
            body % "MERGE INTO registry.t USING public.s ON true WHEN MATCHED THEN UPDATE SET a = 2;",
            # database-wide, at the top level as in a body
            "CREATE EXTENSION dblink SCHEMA registry;",
            "CREATE CAST (int AS text) WITH FUNCTION registry.f(int);",
            "CREATE PUBLICATION p FOR TABLE registry.t;",
            "CREATE TRANSFORM FOR registry.t LANGUAGE c (TO SQL WITH FUNCTION registry.f(internal));",
            "CREATE OR REPLACE TRANSFORM FOR registry.t LANGUAGE c (TO SQL WITH FUNCTION registry.f(internal));",
            body % "CREATE SCHEMA registry;",
            # the object created, whatever else is named
            "CREATE DEFAULT CONVERSION public.c FOR 'UTF8' TO 'LATIN1' FROM registry.f;",
            "CREATE CONVERSION public.c FOR 'LATIN1' TO 'UTF8' FROM registry.f;",
            "CREATE STATISTICS public.s ON registry.a, registry.b FROM registry.t;",
            "CREATE STATISTICS registry.s ON a, b FROM public.t;",
            body % "ALTER DOMAIN public.d ADD CHECK (registry.ok(VALUE));",
            # an operator: its own name, and the code and types it names
            "CREATE OPERATOR public.=== (LEFTARG = int, RIGHTARG = int, FUNCTION = registry.eq);",
            "CREATE OPERATOR === (LEFTARG = int, RIGHTARG = int, FUNCTION = registry.eq);",
            body % "CREATE OPERATOR === (LEFTARG = int, RIGHTARG = int, FUNCTION = registry.eq);",
            "CREATE OPERATOR registry.=== (LEFTARG = int, RIGHTARG = int, FUNCTION = public.eq);",
            "CREATE OPERATOR registry.=== (LEFTARG = int, RIGHTARG = int, PROCEDURE = eq);",
            "CREATE OPERATOR registry.=== (LEFTARG = public.t, RIGHTARG = int, FUNCTION = registry.eq);",
            "CREATE OPERATOR registry.=== (LEFTARG = int, FUNCTION = registry.eq, COMMUTATOR = OPERATOR(public.==));",
            "CREATE OPERATOR CLASS registry.c FOR TYPE int USING btree AS STORAGE int;",
            # a comment on what is not the schema's
            "COMMENT ON FUNCTION public.f(int) IS 'x';", "COMMENT ON VIEW public.v IS 'x';",
            "COMMENT ON INDEX public.i IS 'x';", "COMMENT ON TRIGGER t ON public.x IS 'x';",
            "COMMENT ON COLUMN public.x.y IS 'x';", "COMMENT ON EXTENSION dblink IS 'x';",
            "COMMENT ON OPERATOR public.=== (int, int) IS 'x';", body % "COMMENT ON ROLE registry IS 'x';", "COMMENT ON SCHEMA public IS 'x';", "COMMENT ON INDEX i IS 'x';",
        ]
        for statement in bad:
            with self.subTest(bad=statement):
                self.assertTrue(pgmigrate.outside(statement, "registry"))
        # no SQL Postgres takes, and no reason to crash
        self.assertTrue(pgmigrate.outside(body % "EXECUTE U&'SELECT 1 FROM public.x' UESCAPE '';", "registry"))
        good = [
            "COMMENT ON FUNCTION registry.f(int) IS 'x';", "COMMENT ON VIEW registry.v IS 'x';",
            "COMMENT ON INDEX registry.i IS 'x';", "COMMENT ON TRIGGER t ON registry.a IS 'x';",
            "COMMENT ON COLUMN registry.a.b IS 'x';", "COMMENT ON DOMAIN registry.d IS 'x';",
            "COMMENT ON ROUTINE registry.f(int) IS 'x';", "COMMENT ON AGGREGATE registry.f(int) IS 'x';",
            "COMMENT ON POLICY p ON registry.a IS 'x';", "COMMENT ON RULE r ON registry.a IS 'x';",
            "COMMENT ON CONSTRAINT c ON registry.a IS 'x';",
            "COMMENT ON OPERATOR registry.=== (int, int) IS 'x';",
            "COMMENT ON SCHEMA registry IS 'x';", "COMMENT ON MATERIALIZED VIEW registry.v IS 'x';",
            "CREATE STATISTICS registry.s ON a, b FROM registry.t;",
            "CREATE STATISTICS IF NOT EXISTS registry.s (ndistinct) ON a, lower(b) FROM registry.t;",
            "CREATE OPERATOR registry.=== (LEFTARG = int, RIGHTARG = int, FUNCTION = registry.eq);",
            "CREATE OPERATOR registry.=== (LEFTARG = int, FUNCTION = registry.eq, JOIN = eqjoinsel, HASHES, "
            "COMMUTATOR = OPERATOR(registry.===));",
            body % "CREATE OPERATOR registry.= (LEFTARG = int, RIGHTARG = int, FUNCTION = registry.eq);",
            "CREATE DEFAULT CONVERSION registry.c FOR 'UTF8' TO 'LATIN1' FROM registry.f;",
            # the schema's own function of that name is its own code
            body % "PERFORM registry.set_config('role');",
            body % "DO $d$ BEGIN UPDATE registry.x SET a = 1; END $d$;",
            body % "EXECUTE U&'INSERT INTO registry.t SELECT 1 FROM !0072egistry.x' UESCAPE '!';",
            body % "ALTER INDEX registry.x RENAME TO y;",
            # each UPDATE here is of the schema's own table, or no statement of its own
            body % "WITH u AS (UPDATE registry.x SET a = 1 RETURNING a) INSERT INTO registry.t VALUES (1);",
            body % "INSERT INTO registry.t VALUES (1) ON CONFLICT (a) DO UPDATE SET a = 2;",
            body % "UPDATE ONLY registry.t SET a = 1;",
            body % "LOCK TABLE registry.t IN SHARE UPDATE EXCLUSIVE MODE;",
            # update, load and copy are names a column may have
            "CREATE TABLE registry.t (update timestamptz, b int);", "CREATE TABLE registry.t (b int, update int);",
            "CREATE VIEW registry.v AS SELECT update, t.update FROM registry.t t;",
            "CREATE VIEW registry.v AS SELECT CASE WHEN a THEN load ELSE copy END FROM registry.t;",
            "CREATE FOREIGN TABLE registry.t (a int) SERVER s;",
            body % "MERGE INTO registry.t USING registry.s ON true WHEN MATCHED THEN UPDATE SET a = 2;",
            body % "PERFORM 1 FROM registry.t FOR UPDATE OF t; PERFORM 1 FROM registry.t FOR NO KEY UPDATE OF t;",
            "CREATE TRIGGER t BEFORE INSERT OR UPDATE OF a ON registry.t FOR EACH ROW EXECUTE FUNCTION registry.f();",
            "CREATE TRIGGER t BEFORE UPDATE OF a ON registry.t FOR EACH ROW EXECUTE FUNCTION registry.f();",
            "CREATE TRIGGER t INSTEAD OF UPDATE ON registry.v FOR EACH ROW EXECUTE FUNCTION registry.f();",
            "CREATE TRIGGER t AFTER UPDATE OR INSERT ON registry.t FOR EACH ROW EXECUTE FUNCTION registry.f();",
            "CREATE POLICY p ON registry.t FOR UPDATE USING (true);",
            "CREATE RULE r AS ON INSERT TO registry.t DO INSTEAD UPDATE registry.users SET a = 1;",
            "CREATE TABLE registry.t (a int REFERENCES registry.b (a) ON UPDATE CASCADE);",
            body % "EXECUTE E'ALTER TABLE registry.t ADD FOREIGN KEY (a) REFERENCES registry.b (a) ON DELETE CASCADE';",
        ]
        for statement in good:
            with self.subTest(good=statement):
                self.assertEqual(pgmigrate.outside(statement, "registry"), [])

    def test_the_gaps_listed_in_276_are_closed(self):
        body = "CREATE FUNCTION registry.f() RETURNS void LANGUAGE plpgsql AS $$ BEGIN %s END $$;"
        atomic = "EXECUTE 'CREATE FUNCTION registry.g() RETURNS void LANGUAGE sql BEGIN ATOMIC %s; END';"
        for inner in (
                "FOR r IN EXPLAIN ANALYZE VERBOSE UPDATE {}.x SET a = 1 LOOP RETURN; END LOOP;",
                "FOR r IN EXPLAIN VERBOSE UPDATE {}.x SET a = 1 LOOP RETURN; END LOOP;",
                atomic % "UPDATE {}.x SET a = 1",
                atomic % "MERGE INTO registry.t USING {}.x ON true WHEN MATCHED THEN DO NOTHING",
                "EXECUTE 'PREPARE p AS UPDATE {}.x SET a = 1';", "EXECUTE 'PREPARE p (int) AS UPDATE {}.x SET a = $1';",
                "DO LANGUAGE 'plpgsql' $d$ BEGIN UPDATE {}.x SET a = 1; END $d$;",
                "DO LANGUAGE \"plpgsql\" $d$ BEGIN UPDATE {}.x SET a = 1; END $d$;",
                "IF true THEN UPDATE {}.x SET a = 1; END IF;",
                "IF a THEN PERFORM 1; ELSE UPDATE {}.x SET a = 1; END IF;",
                "LOOP UPDATE {}.x SET a = 1; END LOOP;", "PREPARE p AS UPDATE {}.x SET a = 1;",
                "PERFORM 1 AS a; PREPARE p AS UPDATE {}.x SET a = 1;"):
            with self.subTest(inner=inner):
                self.assertTrue(pgmigrate.outside(body % inner.format("public"), "registry"))
                self.assertEqual(pgmigrate.outside(body % inner.format("registry"), "registry"), [])
        self.assertTrue(pgmigrate.outside(
            "CREATE OPERATOR registry.=== (LEFTARG = int, RIGHTARG = int, FUNCTION = eq);", "registry"))
        # update is a name a column may have
        for statement in ("CREATE TYPE registry.c AS (update timestamptz, b int);",
                          "CREATE TYPE registry.c AS (b int, update timestamptz);",
                          "CREATE VIEW registry.v AS SELECT a FROM registry.t WHERE a > update AND b;",
                          "CREATE VIEW registry.v AS SELECT a AS update FROM registry.t;",
                          "INSERT INTO registry.t SELECT a AS update FROM registry.t;",
                          body % "CREATE TYPE registry.c AS (update int, b int);",
                          body % "EXECUTE 'PREPARE p AS SELECT a AS update FROM registry.t';",
                          # so is atomic, which starts a statement only after BEGIN
                          body % "ALTER TABLE registry.t ALTER COLUMN atomic SET NOT NULL;",
                          body % "UPDATE registry.t atomic SET a = 1;"):
            with self.subTest(good=statement):
                self.assertEqual(pgmigrate.outside(statement, "registry"), [])

    def test_a_begin_atomic_body_is_one_statement(self):
        create = "CREATE OR REPLACE FUNCTION registry.g() RETURNS int LANGUAGE sql BEGIN ATOMIC %s END"
        for inner in ("UPDATE {}.x SET a = 1;", "SELECT CASE WHEN a THEN 1 ELSE 2 END FROM {}.x; SELECT 1;",
                      "SELECT 1; INSERT INTO registry.t SELECT 1 FROM {}.x;", "SELECT 'END;' FROM {}.x;",
                      "SELECT 1 AS case, 2 end, 3 case FROM {}.x;", "SELECT 1; /* ; END */ SELECT 1 FROM {}.x;"):
            with self.subTest(inner=inner):
                own, other = (create % inner.format(schema) for schema in ("registry", "public"))
                self.assertEqual(len(pgmigrate.statements(own + ";\n" + other)), 2)
                self.assertEqual(pgmigrate.outside(own + ";" + other + ";", "registry"), pgmigrate.statements(other))
        self.assertEqual(pgmigrate.outside(create % "" + "; " + create % "", "registry"), [])
        self.assertEqual(len(pgmigrate.statements(create % "" + "; SELECT 1;")), 2)
        # what follows it is read on its own
        own = (create % "SELECT 1 case;").replace("FUNCTION", "procedure").replace("BEGIN ATOMIC", "begin\natomic")
        self.assertEqual(pgmigrate.outside(own + "; COPY registry.t FROM '/x';", "registry"),
                         ["COPY registry.t FROM '/x'"])
        # quotes and comments are no part of the body's shape; any case and any space will do
        create = create.replace("OR REPLACE ", "")
        copy = "COPY registry.t FROM '/x'"
        for own in (create % "SELECT 'a; END', 1; SELECT b FROM registry.x;",
                    create % "SELECT $q$a; END$q$, 1; SELECT b FROM registry.x;",
                    create % 'SELECT 1 AS "a; END"; SELECT b FROM registry.x;',
                    (create % "UPDATE registry.x SET a = 1;").replace(" ATOMIC ", "/**/ATOMIC\n"),
                    (create % "with a AS (SELECT 1) SELECT 1; (SELECT 1); values (1); TABLE registry.x;").lower(),
                    (create % "SELECT 1; WITH a AS (SELECT 1) SELECT 1;").replace(" LANGUAGE", "\nLANGUAGE"),
                    create % "MERGE INTO registry.t USING registry.x ON true WHEN MATCHED THEN DO NOTHING; SELECT 1;",
                    create % "SELECT 1; MERGE INTO registry.t USING registry.x ON true WHEN MATCHED THEN DO NOTHING;",
                    create % "SELECT 1; INSERT INTO registry.t VALUES (1); UPDATE registry.x SET a = 1;",
                    "CREATE FUNCTION registry.g(a text DEFAULT 'begin atomic') RETURNS int LANGUAGE sql AS 'SELECT 1'",
                    "CREATE FUNCTION registry.g() RETURNS text LANGUAGE sql AS $$ SELECT 'begin atomic' $$"):
            with self.subTest(own=own):
                self.assertEqual(pgmigrate.outside(own + "; " + copy + ";", "registry"), [copy])
        # what is no such body is split at each semicolon, so nothing after it goes unread
        for head in ("CREATE FUNCTION registry.f() RETURNS int LANGUAGE sql RETURN (SELECT begin atomic FROM registry.t)",
                     create % "SELECT 1; /* a /* b */ c */", (create % "SELECT 1;")[:-4]):
            for after in ("", "; CREATE FUNCTION registry.h() RETURNS int LANGUAGE sql BEGIN ATOMIC SELECT 1; END"):
                with self.subTest(head=head, after=after):
                    found = pgmigrate.outside(head + "; " + copy + "; SET ROLE bob" + after + ";", "registry")
                    self.assertEqual(found[-2:], [copy, "SET ROLE bob"])
        # an END after these is a statement of its own, which ends the migration's transaction
        for head in (create % "", (create % "").lower(), "CREATE VIEW registry.v AS SELECT begin atomic FROM registry.t",
                     "CREATE FUNCTION registry.f() RETURNS int LANGUAGE sql RETURN (SELECT begin atomic FROM registry.t)",
                     "CREATE FUNCTION registry.g(a text DEFAULT 'begin atomic') RETURNS int LANGUAGE sql AS 'SELECT 1'",
                     "CREATE FUNCTION registry.g() RETURNS text LANGUAGE sql AS 'SELECT begin atomic FROM registry.t'",
                     "CREATE FUNCTION registry.g() RETURNS text LANGUAGE sql AS $$ SELECT 'begin atomic' $$"):
            with self.subTest(head=head):
                self.assertEqual(pgmigrate.statements(head + "; SELECT 1; END;"), [head, "SELECT 1", "END"])
        head = (create % "SELECT 1;")[:-5]
        self.assertEqual(pgmigrate.statements(head + "; SELECT 2; " + copy), [head, "SELECT 2", copy])
        # begin may be a column, and atomic its alias: no body starts there
        view = "CREATE VIEW registry.v AS SELECT begin atomic FROM registry.t"
        self.assertEqual(pgmigrate.statements(view + "; SELECT 1;"), [view, "SELECT 1"])

    def test_outside_lists_what_reaches_beyond_the_schema(self):
        good = ("CREATE TABLE IF NOT EXISTS registry.a (id text PRIMARY KEY,\n"
                "  b text REFERENCES registry.b (id) ON DELETE CASCADE);\n"
                "CREATE INDEX IF NOT EXISTS a_b ON registry.a (b);\n")
        good += ("CREATE TYPE registry.status AS ENUM ('a');\nCREATE VIEW registry.v AS SELECT id FROM registry.a;\n"
                 "INSERT INTO registry.a (id) VALUES ('x');\nUPDATE registry.a SET b = NULL;\n"
                 "ALTER TABLE registry.a ADD COLUMN c text;\nCOMMENT ON TABLE registry.a IS 'x';\n"
                 "CREATE TRIGGER t BEFORE INSERT OR UPDATE ON registry.a FOR EACH ROW "
                 "EXECUTE FUNCTION registry.touch();\n"
                 "CREATE FUNCTION registry.touch() RETURNS trigger LANGUAGE plpgsql AS $$\n"
                 "BEGIN NEW.b := 'x;y'; RETURN NEW; END $$;\n"
                 "CREATE SCHEMA IF NOT EXISTS registry; /* a ; inside a comment */ -- and here;\n"
                 # FROM that is not a table: in a comparison, inside a function call, a set-returning function
                 "CREATE FUNCTION registry.stamp() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN\n"
                 "  IF NEW.s IS DISTINCT FROM OLD.s THEN NEW.at := now(); END IF; RETURN NEW; END $$;\n"
                 "CREATE VIEW registry.y AS SELECT EXTRACT(year FROM a.at) AS y, substring(a.id FROM 2) AS s,\n"
                 "  trim(both 'x' FROM a.id) AS t FROM registry.a a JOIN registry.b AS b ON b.id = a.b;\n"
                 "INSERT INTO registry.n (i) SELECT g FROM generate_series(1, 10) g;\n"
                 "CREATE VIEW registry.z AS SELECT * FROM registry.a x, registry.b AS y, ONLY registry.c;\n"
                 "INSERT INTO registry.t (x) VALUES (E'it\\'s; fine');\n"
                 "CREATE TABLE registry.d (a$b$ int, c text);\n"
                 "INSERT INTO registry.a (id) VALUES ('x') ON CONFLICT (id) DO NOTHING;\n"
                 "CREATE OR REPLACE TRIGGER t2 AFTER INSERT ON registry.a FOR EACH ROW EXECUTE FUNCTION registry.f();\n"
                 "CREATE POLICY p ON registry.a USING (true);\n"
                 "CREATE VIEW registry.j AS SELECT * FROM registry.a a JOIN registry.b b ON a.b = b.id\n"
                 "  LEFT JOIN (SELECT id FROM registry.c) c ON true, registry.d AS d(x, y), (SELECT 1) s,\n"
                 "  LATERAL registry.f(a.id) l, registry.e TABLESAMPLE SYSTEM (10) REPEATABLE (1), registry.g;\n"
                 "CREATE VIEW registry.k AS SELECT trim('(') AS t FROM registry.a;\n"
                 "CREATE FUNCTION registry.one() RETURNS int LANGUAGE sql AS 'SELECT count(*) FROM registry.a';\n"
                 # ON in a string is text; a join's ON, however nested, is a condition
                 "INSERT INTO registry.s (k, v) VALUES ('mode', 'log on startup'), ($$x$$, $$turned on$$);\n"
                 "CREATE TABLE registry.h (id int, note text DEFAULT 'on hold');\n"
                 "CREATE FUNCTION registry.two() RETURNS int LANGUAGE sql AS\n"
                 "  'SELECT count(*) FROM registry.a a JOIN registry.b b ON a.id = b.id';\n"
                 "INSERT INTO registry.a (id) VALUES ('y') ON CONFLICT ON CONSTRAINT a_pkey DO NOTHING;\n"
                 "CREATE VIEW registry.m AS SELECT * FROM registry.a JOIN registry.b JOIN registry.c ON true ON true\n"
                 "  JOIN registry.d * ON true;\n"
                 "CREATE RULE r AS ON UPDATE TO registry.a DO ALSO INSERT INTO registry.log VALUES (1);\n"
                 "CREATE FUNCTION registry.three() RETURNS int LANGUAGE plpgsql AS $$ BEGIN -- users' rows\n"
                 "  RETURN (SELECT count(*) FROM registry.a); -- don't\nEND $$;\n")
        self.assertEqual(pgmigrate.outside(good, "registry"), [])
        self.assertEqual(pgmigrate.outside('CREATE TABLE IF NOT EXISTS "user".a (id text);', "user"), [])
        for bad in ("CREATE TABLE memories (id text);", "CREATE TABLE public.x (id text);",
                    "DROP TABLE registry.a;", "SET search_path TO registry;", "DELETE FROM registry.a;",
                    "CREATE INDEX i ON other.a (b);", "CREATE TYPE status AS ENUM ('a');",
                    "INSERT INTO public.users VALUES (1);", "CREATE VIEW v AS SELECT 1;", "UPDATE other.t SET x = 1;",
                    "CREATE SEQUENCE s;", "ALTER TABLE public.x ADD COLUMN y text;",
                    "CREATE TRIGGER t BEFORE INSERT OR UPDATE ON public.x FOR EACH ROW EXECUTE FUNCTION registry.f();",
                    "GRANT ALL ON registry.a TO PUBLIC;", "ALTER SCHEMA registry RENAME TO other;",
                    "LOCK TABLE registry.a;",
                    # a second statement on the same line, or after a trailing comment
                    "CREATE TABLE registry.t (id int); ALTER ROLE app SUPERUSER;",
                    "UPDATE registry.t SET x = 1; COPY registry.t TO PROGRAM 'id';",
                    "CREATE TABLE registry.t (id int); -- x\nCREATE EXTENSION dblink;",
                    # a bare name equal to the schema resolves through search_path, not into the schema
                    "CREATE TABLE registry (id int);", "INSERT INTO registry VALUES (1);",
                    # another schema's data read into this one
                    "CREATE TABLE registry.t AS SELECT * FROM public.users;",
                    "CREATE VIEW registry.v AS SELECT * FROM registry.a JOIN other.b USING (id);",
                    "ALTER TABLE registry.a SET SCHEMA public;",
                    "CREATE VIEW registry.v AS SELECT * FROM registry.a, public.users;",
                    "CREATE VIEW registry.v AS SELECT * FROM registry.a a, public.users u;",
                    # an escaped quote in an E-string, or a $ inside a name, must not hide the next statement
                    "INSERT INTO registry.t (x) VALUES (E'\\''); ALTER ROLE app SUPERUSER; -- '\n",
                    "CREATE TABLE registry.t (a$b$ int); ALTER ROLE app SUPERUSER; -- $b$\n",
                    # ON names the table of a trigger, policy or rule; an event trigger is database-wide
                    "CREATE OR REPLACE TRIGGER t AFTER INSERT ON public.x FOR EACH ROW EXECUTE FUNCTION registry.f();",
                    "CREATE POLICY p ON public.x USING (EXISTS (SELECT 1 FROM registry.a));",
                    "CREATE RULE r AS ON INSERT TO public.x DO INSTEAD INSERT INTO registry.log VALUES (1);",
                    "CREATE EVENT TRIGGER e ON ddl_command_start EXECUTE FUNCTION registry.f();",
                    # a ( inside a string, or any shape of FROM item before a comma, hides no table
                    "CREATE VIEW registry.v AS SELECT trim('(') FROM public.u;",
                    "CREATE VIEW registry.v AS SELECT substring(x, '^\\(') AS s FROM public.u;",
                    "CREATE VIEW registry.v AS SELECT * FROM (SELECT 1) s, public.u;",
                    "CREATE VIEW registry.v AS SELECT * FROM registry.a a, LATERAL (SELECT 1) s, public.users;",
                    "CREATE VIEW registry.v AS SELECT * FROM registry.a AS a(x, y), public.u;",
                    "CREATE VIEW registry.v AS SELECT * FROM registry.a TABLESAMPLE SYSTEM (10), public.u;",
                    "CREATE VIEW registry.v AS SELECT * FROM registry.a JOIN registry.b ON true, public.u;",
                    "CREATE VIEW registry.v AS SELECT * FROM generate_series(1, 2) g, public.u;",
                    "CREATE VIEW registry.v AS SELECT * FROM public.f(1);",
                    # a function body written as a quoted string is SQL too
                    "CREATE FUNCTION registry.f() RETURNS int LANGUAGE sql AS 'SELECT 1 FROM public.u';",
                    # an apostrophe in a comment inside a body, or an E-string, hides nothing
                    "CREATE FUNCTION registry.f() RETURNS int LANGUAGE sql AS $$ -- don't\n"
                    " SELECT count(*) FROM public.u; -- it's\n$$;",
                    "CREATE FUNCTION registry.f() RETURNS int LANGUAGE plpgsql AS $$ BEGIN -- users' rows\n"
                    " RETURN (SELECT count(*) FROM public.u); -- don't\nEND $$;",
                    "CREATE FUNCTION registry.f() RETURNS void LANGUAGE plpgsql AS $$ BEGIN\n"
                    " UPDATE public.x SET y = 1; END $$;",
                    "INSERT INTO registry.t SELECT E'\\'', x FROM public.u WHERE y = 'z';",
                    # a rule's table follows TO, whatever the event
                    "CREATE RULE r AS ON UPDATE TO public.x DO ALSO INSERT INTO registry.log VALUES (1);",
                    "CREATE RULE r AS ON DELETE TO public.x DO ALSO INSERT INTO registry.log VALUES (1);",
                    "CREATE OR REPLACE RULE r AS ON SELECT TO public.x DO INSTEAD SELECT 1;"):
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
        self.assertEqual(jsonschema_lite.errors(self.SCHEMA, {"name": "ab\n", "roles": []}),
                         ["/name: does not match ^[a-z]+(-[a-z]+)*$"])
        for pattern in ("^a$|^b$", "^(a$|b)", "^a$"):
            self.assertEqual(jsonschema_lite.errors({"type": "string", "pattern": pattern}, "a\n"),
                             [": does not match %s" % pattern], pattern)
            self.assertEqual(jsonschema_lite.errors({"type": "string", "pattern": pattern}, "a"), [], pattern)
        self.assertEqual(jsonschema_lite.errors({"type": "string", "pattern": "^[$]x$"}, "$x"), [])
        self.assertEqual(jsonschema_lite.errors({"type": "string", "pattern": "^a\\$$"}, "a$"), [])

    def test_classes_are_ascii_as_in_ecma_262(self):
        self.assertTrue(jsonschema_lite.errors({"type": "string", "pattern": "^\\d{4}$"}, "\u0661\u0662\u0663\u0664"))
        self.assertEqual(jsonschema_lite.errors({"type": "string", "pattern": "^\\d{4}$"}, "2026"), [])
        self.assertTrue(jsonschema_lite.errors(self.SCHEMA, {"name": "abcdefghi", "roles": []}))

    def test_an_unknown_keyword_is_an_error_not_a_pass(self):
        for schema, record in (({"type": "string", "format": "email"}, "x"),
                               ({"type": "object", "properties": {"x": {"typo": 1}}}, {}),
                               ({"type": "object", "additionalProperties": {"type": "string"}}, {"a": 1}),
                               ({"type": "number"}, 1), ({"type": ["string", "null"]}, "x"),
                               ({"type": "array", "items": {"format": "email"}}, [])):
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                jsonschema_lite.errors(schema, record)

    def test_enum_compares_types_too(self):
        self.assertEqual(jsonschema_lite.errors({"enum": [1]}, True), [": not one of 1"])
        self.assertEqual(jsonschema_lite.errors({"enum": [1]}, 1), [])
        self.assertEqual(jsonschema_lite.errors({"enum": [[1]]}, [True]), [": not one of [1]"])
        self.assertEqual(jsonschema_lite.errors({"enum": [{"a": 0}]}, {"a": False}), [': not one of {"a": 0}'])
        self.assertEqual(jsonschema_lite.errors({"enum": [[1, {"a": "b"}]]}, [1, {"a": "b"}]), [])
        self.assertEqual(jsonschema_lite.errors({"enum": [1.0]}, 1), [])  # one number in JSON
        self.assertEqual(jsonschema_lite.errors({"enum": [2]}, 2.0), [])

    def test_validate_raises_with_every_problem(self):
        with self.assertRaises(jsonschema_lite.Invalid) as caught:
            jsonschema_lite.validate(self.SCHEMA, {})
        self.assertIn("/name: required", str(caught.exception))
        self.assertIn("/roles: required", str(caught.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
