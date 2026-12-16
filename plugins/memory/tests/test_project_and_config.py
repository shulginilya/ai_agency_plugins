#!/usr/bin/env python3
"""Which project a directory is (AC5) and where the connection string lives (AC4)."""

from __future__ import annotations

import importlib
import json
from urllib.parse import parse_qs, urlsplit
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import isolated_env
import memconfig
import memproject


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "init.defaultBranch=main", *args], cwd=str(root), check=True, capture_output=True)


class RemoteTests(unittest.TestCase):
    def test_every_form_of_one_repository_is_one_project(self):
        forms = [
            "git@github.com:Owner/Repo.git", "https://github.com/owner/repo", "https://github.com/owner/repo.git/",
            "ssh://git@github.com/owner/repo.git", "ssh://git@github.com:22/owner/repo",
            "git://github.com/owner/repo.git", "HTTPS://GitHub.com/Owner/Repo",
        ]
        for url in forms:
            with self.subTest(url=url):
                self.assertEqual(memproject.normalize_remote(url, Path("/x")), "github.com/owner/repo")

    def test_credentials_in_a_remote_are_dropped(self):
        got = memproject.normalize_remote("https://me:" + "s3cretpw@github.com/o/r.git", Path("/x"))
        self.assertEqual(got, "github.com/o/r")
        got = memproject.normalize_remote("https://me:p@ss@gitlab.example.com/g/sub/r", Path("/x"))
        self.assertEqual(got, "gitlab.example.com/g/sub/r")

    def test_different_repositories_differ(self):
        a = memproject.normalize_remote("git@github.com:o/a.git", Path("/x"))
        b = memproject.normalize_remote("git@gitlab.com:o/a.git", Path("/x"))
        self.assertNotEqual(a, b)

    def test_a_local_path_remote_is_a_path_not_a_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = memproject.normalize_remote("../bare.git", Path(tmp) / "work")
            self.assertTrue(got.startswith("path:"), got)
            self.assertIn("bare", got)
        self.assertTrue(memproject.normalize_remote("C:\\repos\\x", Path("/x")).startswith("path:"))


class DirectoryTests(unittest.TestCase):
    def test_the_origin_remote_names_the_project_from_any_subdirectory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, "init", "-q")
            git(root, "remote", "add", "origin", "git@github.com:o/r.git")
            (root / "a" / "b").mkdir(parents=True)
            self.assertEqual(memproject.identify(root), "github.com/o/r")
            self.assertEqual(memproject.identify(root / "a" / "b"), "github.com/o/r")

    def test_without_a_remote_it_is_the_root_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            git(root, "init", "-q")
            (root / "sub").mkdir()
            expected = "dir:" + root.as_posix()
            self.assertEqual(memproject.identify(root).lower(), expected.lower())
            self.assertEqual(memproject.identify(root / "sub").lower(), expected.lower())

    def test_the_root_is_the_repositorys_top_from_any_subdirectory_and_the_directory_outside_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            top = Path(tmp).resolve() / "repo"
            (top / "a" / "b").mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(top)], check=True)
            self.assertEqual(memproject.root(top / "a" / "b").resolve(), top)
            self.assertEqual(memproject.root(top).resolve(), top)
            plain = Path(tmp) / "plain"
            plain.mkdir()
            self.assertEqual(memproject.root(plain), plain)

    def test_outside_git_it_is_the_directory_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["GIT_CEILING_DIRECTORIES"] = str(Path(tmp).resolve().parent)
            try:
                got = memproject.identify(Path(tmp))
            finally:
                del os.environ["GIT_CEILING_DIRECTORIES"]
            self.assertEqual(got.lower(), "dir:" + Path(tmp).resolve().as_posix().lower())
            self.assertIsNone(memproject.head_commit(Path(tmp) / "missing"))


class ConfigTests(unittest.TestCase):
    URI = "postgresql://captain:" + "pw-123456@ep-calm-sea-123-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = isolated_env(Path(self.tmp.name))

    def test_paths_are_under_the_user_directories_never_the_repository(self):
        path = memconfig.config_path(self.env)
        self.assertEqual(path, Path(self.tmp.name) / "config" / "ai-agency" / "memory.json")
        self.assertEqual(memconfig.venv_dir(self.env), Path(self.tmp.name) / "data" / "ai-agency" / "memory" / "venv")
        home = {k: v for k, v in self.env.items() if not k.startswith("XDG_")}
        self.assertEqual(memconfig.config_path(home), Path.home() / ".config" / "ai-agency" / "memory.json")

    def test_save_and_load_and_the_file_is_the_users_only(self):
        self.assertEqual(memconfig.load(self.env), {})
        self.assertIsNone(memconfig.uri(self.env))
        memconfig.save({"uri": self.URI}, self.env)
        self.assertEqual(memconfig.uri(self.env), self.URI)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(memconfig.config_path(self.env).stat().st_mode), 0o600)
        self.assertEqual([p.name for p in memconfig.config_path(self.env).parent.iterdir()], ["memory.json"])

    def test_the_environment_variable_wins(self):
        memconfig.save({"uri": self.URI}, self.env)
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://other/db")
        self.assertEqual(memconfig.uri(env), "postgresql://other/db")

    def test_the_driver_setup_installed_becomes_importable_in_both_layouts(self):
        for layout in (("lib", "python3.99", "site-packages"), ("Lib", "site-packages")):
            with self.subTest(layout=layout[0]), tempfile.TemporaryDirectory() as tmp:
                env = isolated_env(Path(tmp))
                packages = memconfig.venv_dir(env).joinpath(*layout)
                packages.mkdir(parents=True)
                (packages / "memory_fake_driver.py").write_text("VALUE = 7\n", encoding="utf-8")
                before = list(sys.path)
                try:
                    memconfig.add_driver_path(env)
                    self.assertEqual(importlib.import_module("memory_fake_driver").VALUE, 7)
                finally:
                    sys.path[:] = before
                    sys.modules.pop("memory_fake_driver", None)
                    importlib.invalidate_caches()

    def test_a_corrupt_file_is_an_error_that_does_not_quote_it(self):
        path = memconfig.config_path(self.env)
        path.parent.mkdir(parents=True)
        for text in ('{"uri": "' + self.URI, '["' + self.URI + '"]', json.dumps({"uri": 5})):
            with self.subTest(text=text[:20]):
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(memconfig.ConfigError) as caught:
                    memconfig.uri(self.env)
                self.assertNotIn("pw-123456", str(caught.exception))

    def test_redaction_removes_a_password_given_as_a_setting(self):
        for uri in ("postgresql://ci@127.0.0.1/postgres?password=hun%zzter",
                    "postgresql://ci@127.0.0.1/postgres?sslmode=require&password=p%40ss-123456"):
            with self.subTest(uri=uri):
                password = uri.split("password=", 1)[1]
                message = 'invalid token: "%s" or "%s"' % (password, password.replace("%40", "@"))
                clean = memconfig.redact(message, uri)
                self.assertNotIn(password, clean)
                self.assertNotIn("p@ss-123456", clean)

    def test_redaction_removes_the_password_from_any_message(self):
        message = "cannot reach %s (password pw-123456)" % self.URI
        clean = memconfig.redact(message, self.URI)
        self.assertNotIn("pw-123456", clean)
        self.assertNotIn("pw-123456", memconfig.redact("failed: " + self.URI))


class EnvFileTests(unittest.TestCase):
    """#259: the ai_agency_plugins root's .env always wins, then the environment, then the saved config file."""
    FILE_URI = "postgresql://a:" + "env-file-pw@ep-a.neon.tech/db"
    ENV_URI = "postgresql://b:" + "env-var-pw@ep-b.neon.tech/db"
    SAVED_URI = "postgresql://c:" + "saved-pw@ep-c.neon.tech/db"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "ai_agency_plugins"
        self.repo.mkdir()
        self.env = isolated_env(Path(self.tmp.name), AI_AGENCY_PLUGINS_DIR=str(self.repo))
        memconfig.save({"uri": self.SAVED_URI}, self.env)

    def write(self, text, folder=None):
        ((folder or self.repo) / ".env").write_text(text, encoding="utf-8")

    def test_the_env_file_wins_over_the_environment_and_the_config(self):
        self.write("AI_AGENCY_MEMORY_URI=%s\n" % self.FILE_URI)
        env = dict(self.env, AI_AGENCY_MEMORY_URI=self.ENV_URI)
        self.assertEqual(memconfig.uri(env), self.FILE_URI)
        self.assertEqual(memconfig.source(env), str(self.repo / ".env"))

    def test_without_the_key_the_environment_then_the_config_is_used(self):
        self.write("OTHER=1\nAI_AGENCY_MEMORY_URI=\n")
        env = dict(self.env, AI_AGENCY_MEMORY_URI=self.ENV_URI)
        self.assertEqual(memconfig.uri(env), self.ENV_URI)
        self.assertEqual(memconfig.source(env), "environment")
        self.assertEqual(memconfig.uri(self.env), self.SAVED_URI)
        self.assertEqual(memconfig.source(self.env), str(memconfig.config_path(self.env)))

    def test_the_working_projects_env_file_is_never_read(self):
        project = Path(self.tmp.name) / "project"
        project.mkdir()
        self.write("AI_AGENCY_MEMORY_URI=%s\n" % self.FILE_URI, project)
        env = dict(self.env, CLAUDE_PROJECT_DIR=str(project))
        self.assertEqual(memconfig.uri(env), self.SAVED_URI)

    def test_with_no_plugins_repo_known_the_environment_then_the_config_is_used(self):
        self.write("AI_AGENCY_MEMORY_URI=%s\n" % self.FILE_URI)
        env = isolated_env(Path(self.tmp.name))
        self.assertEqual(memconfig.uri(env), self.SAVED_URI)
        self.assertEqual(memconfig.uri(dict(env, AI_AGENCY_MEMORY_URI=self.ENV_URI)), self.ENV_URI)

    def test_nothing_anywhere_is_none(self):
        empty = isolated_env(Path(self.tmp.name) / "other")
        self.assertIsNone(memconfig.uri(empty))
        self.assertIsNone(memconfig.source(empty))


class ConnectionTests(unittest.TestCase):
    NEON = "postgresql://captain:" + "pw-123456@ep-calm-sea-123.eu-central-1.aws.neon.tech/neondb"

    def test_a_hosted_string_without_sslmode_gets_sslmode_and_channel_binding_require(self):
        for given in (self.NEON, self.NEON + "?channel_binding=require", "postgres://u:p@db.example.com:6543/x",
                      self.NEON + "?sslmode="):
            with self.subTest(given=given):
                query = parse_qs(urlsplit(memconfig.connection(given)).query, keep_blank_values=True)
                self.assertEqual(query["sslmode"], ["require"])
                self.assertEqual(query["channel_binding"], ["require"])

    def test_the_rest_of_the_string_is_kept_byte_for_byte(self):
        given = self.NEON + "?options=-c%20statement_timeout%3D5s&password=a%20b&application_name=x+y"
        self.assertEqual(memconfig.connection(given),
                         given + "&sslmode=require&channel_binding=require")
        blank = self.NEON + "?sslmode=&options=-c%20a%3Db"
        self.assertEqual(memconfig.connection(blank),
                         self.NEON + "?options=-c%20a%3Db&sslmode=require&channel_binding=require")

    def test_a_raw_hash_question_mark_or_at_in_the_password_is_refused_without_quoting_it(self):
        for given in ("postgresql://u:p#x-123456@ep.neon.tech/db", "postgresql://u:Secr3t?Word-123456@127.0.0.1/db",
                      "postgresql://u:a@b-123456@ep.neon.tech/db?x=1#y"):
            with self.subTest(given=given), self.assertRaises(memconfig.ConfigError) as caught:
                memconfig.connection(given)
            self.assertIn("percent-encoded", str(caught.exception))
            self.assertNotIn("123456", str(caught.exception))
        self.assertTrue(memconfig.connection("postgresql://u:p%23x%3F%40y@ep.neon.tech/db").startswith(
            "postgresql://u:p%23x%3F%40y@ep.neon.tech/db?sslmode=require"))

    def test_a_hostless_string_sent_elsewhere_by_the_environment_or_a_service_gets_tls(self):
        hostless = "postgresql://u:p@/neondb"
        for env, given in (({"PGHOST": "ep-x.neon.tech"}, hostless), ({"PGHOSTADDR": "203.0.113.7"}, hostless),
                           ({"PGSERVICE": "neon"}, hostless), ({}, hostless + "?service=neon")):
            with self.subTest(env=env, given=given):
                query = parse_qs(urlsplit(memconfig.connection(given, env)).query)
                self.assertEqual(query["sslmode"], ["require"])
        for env in ({}, {"PGHOST": "/var/run/postgresql"}, {"PGHOST": "localhost"}):
            with self.subTest(env=env):
                self.assertEqual(memconfig.connection(hostless, env), hostless)

    def test_a_string_that_names_its_channel_binding_keeps_it(self):
        given = self.NEON + "?sslmode=require&channel_binding=prefer"
        self.assertEqual(memconfig.connection(given), given)

    def test_a_remote_host_hidden_behind_a_local_one_still_gets_tls(self):
        for given in ("postgresql://u:p@localhost:5432,ep-x.neon.tech/db",
                      "postgresql://u:p@/db?host=ep-x.neon.tech",
                      "postgresql://u:p@localhost/db?host=ep-x.neon.tech",
                      "postgresql://u:p@localhost/db?hostaddr=203.0.113.7"):
            with self.subTest(given=given):
                query = parse_qs(urlsplit(memconfig.connection(given)).query)
                self.assertEqual(query["sslmode"], ["require"])

    def test_a_string_that_names_its_sslmode_keeps_it(self):
        for mode in ("verify-full", "disable"):
            with self.subTest(mode=mode):
                given = "%s?sslmode=%s" % (self.NEON, mode)
                self.assertEqual(memconfig.connection(given), given)

    def test_a_local_database_is_left_as_given(self):
        for given in ("postgresql://ci:throwaway@127.0.0.1:5432/postgres", "postgresql://u@localhost/x",
                      "postgresql://u@[::1]:5432/x", "postgresql:///x", "postgresql://u@localhost,127.0.0.1:5433/x",
                      "postgresql://u@/x?host=/var/run/postgresql"):
            with self.subTest(given=given):
                self.assertEqual(memconfig.connection(given, {}), given)

    def test_any_other_string_is_refused_without_quoting_it(self):
        for given in ("http://u:pw-123456@x/", "mysql://u:pw-123456@x/db", "pw-123456", ""):
            with self.subTest(given=given), self.assertRaises(memconfig.ConfigError) as caught:
                memconfig.connection(given)
            self.assertNotIn("pw-123456", str(caught.exception))

    def test_the_pause_mark_sits_beside_the_config_and_is_all_that_pauses(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = isolated_env(Path(tmp))
            self.assertFalse(memconfig.paused(env))
            mark = memconfig.paused_path(env)
            self.assertEqual(mark.parent, memconfig.config_path(env).parent)
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text("paused\n", encoding="utf-8")
            self.assertTrue(memconfig.paused(env))
            self.assertEqual(memconfig.load(env), {})  # the config is not what pauses


if __name__ == "__main__":
    unittest.main(verbosity=2)
