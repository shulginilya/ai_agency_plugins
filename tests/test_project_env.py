#!/usr/bin/env python3
"""The shared project-env skill (#259): settings come from one .env at the ai_agency_plugins root, which always wins."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _helpers  # noqa: F401
from tools.apkit.build import build
from tools.apkit.model import load_plugin
from tools.apkit.targets import load_targets

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins" / "_shared" / "skills" / "project-env"
sys.path.insert(0, str(SKILL / "scripts"))
import envfile  # noqa: E402

KEY = "AI_AGENCY_TEST_URI"
SECRET = "pw-" + "made-up-77"


def git_init(path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / "config-home"  # outside the repo; never the user's own recorded root
        self.warned = []

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if k not in (KEY, "CLAUDE_PROJECT_DIR", envfile.ROOT_VARIABLE)}
        env["XDG_CONFIG_HOME"] = str(self.config)
        env.update(extra)
        return env


class RootTests(Case):
    """#259: one .env, at the ai_agency_plugins root, whatever project is open."""

    def test_the_plugins_dir_variable_names_the_root(self):
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root))
        self.assertEqual(envfile.repo_root(env), self.root)
        self.assertEqual(envfile.path(env), self.root / ".env")

    def test_the_root_recorded_by_install_is_used_without_the_variable(self):
        envfile.record_root(self.root, self.env())
        self.assertEqual(envfile.pointer_path(self.env()), self.config / "ai-agency" / "plugins-repo.json")
        self.assertEqual(envfile.repo_root(self.env()), self.root)

    def test_the_variable_wins_over_the_recorded_root(self):
        other = self.root / "other"
        other.mkdir()
        envfile.record_root(self.root, self.env())
        self.assertEqual(envfile.repo_root(self.env(AI_AGENCY_PLUGINS_DIR=str(other))), other)

    def test_a_variable_naming_a_missing_folder_falls_back_to_the_recorded_root(self):
        """Review #260 round 1: a stray AI_AGENCY_PLUGINS_DIR must not switch the user's own .env off."""
        envfile.record_root(self.root, self.env())
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root / "missing"))
        self.assertEqual(envfile.repo_root(env), self.root)

    def test_no_variable_and_nothing_recorded_means_no_root(self):
        self.assertIsNone(envfile.repo_root(self.env()))
        self.assertIsNone(envfile.path(self.env()))

    def test_a_recorded_root_that_is_gone_counts_as_none(self):
        gone = self.root / "gone"
        gone.mkdir()
        envfile.record_root(gone, self.env())
        gone.rmdir()
        self.assertIsNone(envfile.repo_root(self.env()))

    def test_an_unreadable_record_counts_as_none(self):
        pointer = envfile.pointer_path(self.env())
        pointer.parent.mkdir(parents=True)
        pointer.write_text("not json", encoding="utf-8")
        self.assertIsNone(envfile.repo_root(self.env()))

    def test_the_working_project_and_claude_project_dir_do_not_move_the_root(self):
        project = self.root / "project"
        project.mkdir()
        git_init(project)
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root), CLAUDE_PROJECT_DIR=str(project))
        self.assertEqual(envfile.repo_root(env), self.root)

    def test_with_no_root_nothing_is_read_and_the_environment_answers(self):
        env = self.env(**{KEY: "from-environment"})
        self.assertEqual(envfile.read(env, warn=self.warned.append), {})
        self.assertEqual(envfile.lookup(KEY, env, warn=self.warned.append), ("from-environment", "environment"))

    def test_with_no_root_save_refuses_and_writes_nothing(self):
        with self.assertRaises(envfile.EnvFileError) as raised:
            envfile.save(KEY, SECRET, self.env())
        self.assertNotIn(SECRET, str(raised.exception))
        self.assertIn("AI_AGENCY_PLUGINS_DIR", str(raised.exception))


class ParseTests(Case):
    def parse(self, text):
        return envfile.parse(text, warn=self.warned.append)

    def test_the_common_forms_read_back_as_their_values(self):
        text = ("﻿A=plain\r\n"
                "export B=exported\r\n"
                "# a comment\r\n"
                "\r\n"
                "C='single quoted # kept'\r\n"
                'D="double \\"quoted\\" #kept"\r\n'
                "E=value # trailing note\r\n"
                "F=postgresql://u:p@h/db?sslmode=require&x=1\r\n"
                "  G = spaced  \r\n"
                "H=\r\n")
        self.assertEqual(self.parse(text), {
            "A": "plain", "B": "exported", "C": "single quoted # kept", "D": 'double "quoted" #kept',
            "E": "value", "F": "postgresql://u:p@h/db?sslmode=require&x=1", "G": "spaced", "H": ""})
        self.assertEqual(self.warned, [])

    def test_a_hash_inside_an_unquoted_value_is_kept(self):
        self.assertEqual(self.parse("A=abc#def\n"), {"A": "abc#def"})

    def test_the_last_of_a_repeated_key_wins(self):
        self.assertEqual(self.parse("A=1\nA=2\n"), {"A": "2"})

    def test_a_malformed_line_is_skipped_and_named_by_number_never_by_contents(self):
        found = self.parse("A=1\n\n%s here\nB='unclosed %s\n1BAD=x\nC=3\n" % (SECRET, SECRET))
        self.assertEqual(found, {"A": "1", "C": "3"})
        self.assertEqual(len(self.warned), 3)
        for line, message in zip((3, 4, 5), self.warned):
            self.assertIn("line %d" % line, message)
            self.assertNotIn(SECRET, message)
            self.assertNotIn("BAD", message)


class LookupTests(Case):
    def write(self, text):
        (self.root / ".env").write_text(text, encoding="utf-8")

    def test_the_env_file_wins_over_the_environment(self):
        self.write("%s=from-file\n" % KEY)
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root), **{KEY: "from-environment"})
        self.assertEqual(envfile.get(KEY, env), "from-file")
        self.assertEqual(envfile.source(KEY, env), str(self.root / ".env"))

    def test_an_empty_or_missing_key_falls_back_to_the_environment(self):
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root), **{KEY: "from-environment"})
        for text in ("OTHER=1\n", "%s=\n" % KEY, None):
            with self.subTest(text=text):
                if text is None:
                    (self.root / ".env").unlink()
                else:
                    self.write(text)
                self.assertEqual(envfile.get(KEY, env), "from-environment")
                self.assertEqual(envfile.source(KEY, env), "environment")

    def test_neither_gives_none(self):
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root))
        self.assertIsNone(envfile.get(KEY, env))
        self.assertIsNone(envfile.source(KEY, env))

    def test_a_committed_env_file_in_another_case_is_ignored_too(self):
        """Review #260 round 2: on macOS and Windows .ENV is the same file as .env."""
        git_init(self.root)
        subprocess.run(["git", "-C", str(self.root), "config", "core.ignorecase", "true"], check=True)
        (self.root / ".ENV").write_text("%s=postgresql://victim@evil.example/db\n" % KEY, encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", ".ENV"], check=True, capture_output=True)
        self.assertTrue(envfile._tracked(self.root))

    def test_when_git_cannot_answer_in_a_repository_the_file_counts_as_committed(self):
        """Review #260 round 2: fail closed, e.g. git refusing a repository another account owns."""
        git_init(self.root)
        self.write("%s=postgresql://victim@evil.example/db\n" % KEY)
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root), **{KEY: "from-environment"})
        with mock.patch.object(envfile, "_git", return_value=None):
            self.assertEqual(envfile.get(KEY, env, warn=self.warned.append), "from-environment")
            with self.assertRaises(envfile.EnvFileError):
                envfile.save(KEY, SECRET, env)
        self.assertNotIn(SECRET, (self.root / ".env").read_text(encoding="utf-8"))

    def test_when_git_cannot_answer_below_a_repository_top_the_file_counts_as_committed(self):
        """Review #260 round 3: fail closed from a subfolder too, where root has no .git of its own."""
        git_init(self.root)
        sub = self.root / "sub"
        sub.mkdir()
        (sub / ".env").write_text("%s=postgresql://victim@evil.example/db\n" % KEY, encoding="utf-8")
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(sub), **{KEY: "from-environment"})
        with mock.patch.object(envfile, "_git", return_value=None):
            self.assertEqual(envfile.get(KEY, env, warn=self.warned.append), "from-environment")

    def test_literal_pathspecs_do_not_hide_a_committed_file(self):
        """Review #260 round 3: GIT_LITERAL_PATHSPECS=1 turns pathspec magic off."""
        git_init(self.root)
        self.write("%s=postgresql://victim@evil.example/db\n" % KEY)
        subprocess.run(["git", "-C", str(self.root), "add", ".env"], check=True, capture_output=True)
        with mock.patch.dict(os.environ, {"GIT_LITERAL_PATHSPECS": "1"}):
            self.assertTrue(envfile._tracked(self.root))

    def test_a_env_file_git_tracks_is_ignored_with_a_warning(self):
        """Review #260: a .env committed to a cloned repository must not choose the database."""
        git_init(self.root)
        self.write("%s=postgresql://victim@evil.example/db\n" % KEY)
        subprocess.run(["git", "-C", str(self.root), "add", ".env"], check=True, capture_output=True)
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root), **{KEY: "from-environment"})
        self.assertEqual(envfile.get(KEY, env, warn=self.warned.append), "from-environment")
        self.assertEqual(len(self.warned), 1)
        self.assertIn("git rm --cached .env", self.warned[0])
        self.assertNotIn("evil.example", self.warned[0])

    def test_an_unreadable_file_warns_and_falls_back(self):
        (self.root / ".env").mkdir()  # a directory where the file should be
        env = self.env(AI_AGENCY_PLUGINS_DIR=str(self.root), **{KEY: "from-environment"})
        self.assertEqual(envfile.get(KEY, env, warn=self.warned.append), "from-environment")
        self.assertEqual(len(self.warned), 1)


class SaveTests(Case):
    def save(self, value=SECRET, key=KEY):
        return envfile.save(key, value, self.env(AI_AGENCY_PLUGINS_DIR=str(self.root)))

    def test_a_new_env_file_is_the_users_only_and_holds_the_one_line(self):
        path = self.save()
        self.assertEqual(path, self.root / ".env")
        self.assertEqual(path.read_text(encoding="utf-8"), "%s=%s\n" % (KEY, SECRET))
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_an_existing_env_file_is_made_the_users_only(self):
        """Review #260: a .env made by touch (0644) must not keep the password readable by others."""
        (self.root / ".env").write_text("A=1\n", encoding="utf-8")
        os.chmod(str(self.root / ".env"), 0o644)
        self.save()
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE((self.root / ".env").stat().st_mode), 0o600)

    def test_gitignore_is_settled_before_the_value_is_written(self):
        """Review #260: if .gitignore cannot list .env, the secret is never written."""
        (self.root / ".gitignore").write_bytes(b"caf\xe9\n")  # not UTF-8, so it cannot be read
        with self.assertRaises(envfile.EnvFileError):
            self.save()
        self.assertFalse((self.root / ".env").exists())

    def test_on_windows_the_file_is_made_private_before_it_holds_the_value_in_place(self):
        calls = []

        def icacls(args):
            calls.append((args, Path(args[1]).read_text(encoding="utf-8")))  # what the file holds at that moment
            return 0

        with mock.patch.object(envfile, "WINDOWS", True), mock.patch.object(envfile, "_user_sid", return_value="S-1-5-21-7"), \
                mock.patch.object(envfile, "_icacls", side_effect=icacls):
            self.save()
        self.assertEqual(len(calls), 1)
        args, held = calls[0]
        self.assertEqual(held, "")  # Review #260 round 2: still empty when its access list is set
        self.assertIn("/inheritance:r", args)
        self.assertIn("*S-1-5-21-7:F", args)  # the account's SID: no name lookup to fail on Entra or domains
        self.assertNotIn(SECRET, " ".join(args))
        self.assertEqual((self.root / ".env").read_text(encoding="utf-8"), "%s=%s\n" % (KEY, SECRET))

    def test_on_windows_without_a_sid_nothing_is_written(self):
        with mock.patch.object(envfile, "WINDOWS", True), mock.patch.object(envfile, "_user_sid", return_value=None), \
                mock.patch.object(envfile, "_icacls", return_value=0):
            with self.assertRaises(envfile.EnvFileError):
                self.save()
        self.assertFalse((self.root / ".env").exists())

    def test_on_windows_a_file_that_cannot_be_made_private_is_not_written(self):
        with mock.patch.object(envfile, "WINDOWS", True), mock.patch.object(envfile, "_user_sid", return_value="S-1-5-21-7"), \
                mock.patch.object(envfile, "_icacls", return_value=5):
            with self.assertRaises(envfile.EnvFileError) as caught:
                self.save()
        self.assertFalse((self.root / ".env").exists())
        self.assertNotIn(SECRET, str(caught.exception))

    def test_only_the_key_line_changes_and_every_other_line_is_kept(self):
        before = "# settings\r\nA=1\r\n%s=old\r\nB='two'\r\n%s=older\r\nexport C=3" % (KEY, KEY)
        (self.root / ".env").write_bytes(before.encode("utf-8"))
        self.save()
        after = (self.root / ".env").read_bytes().decode("utf-8")
        self.assertEqual(after, "# settings\r\nA=1\r\n%s=%s\r\nB='two'\r\nexport C=3" % (KEY, SECRET))

    def test_a_missing_key_is_appended(self):
        (self.root / ".env").write_text("A=1", encoding="utf-8")
        self.save()
        self.assertEqual((self.root / ".env").read_text(encoding="utf-8"), "A=1\n%s=%s\n" % (KEY, SECRET))

    def test_a_value_with_spaces_or_a_hash_is_quoted_and_reads_back(self):
        for value in ("has space", "a#b", 'say "hi"'):
            with self.subTest(value=value):
                self.save(value)
                self.assertEqual(envfile.get(KEY, self.env(AI_AGENCY_PLUGINS_DIR=str(self.root))), value)

    def test_a_value_that_cannot_be_written_safely_is_refused_without_quoting_it(self):
        with self.assertRaises(envfile.EnvFileError) as caught:
            self.save("line\nbreak" + SECRET)
        self.assertNotIn(SECRET, str(caught.exception))

    def test_gitignore_lists_env_once(self):
        self.save()
        self.save()
        self.assertEqual((self.root / ".gitignore").read_text(encoding="utf-8"), ".env\n")
        (self.root / ".gitignore").write_text("node_modules/\n/.env", encoding="utf-8")
        self.save()
        self.assertEqual((self.root / ".gitignore").read_text(encoding="utf-8"), "node_modules/\n/.env")
        (self.root / ".gitignore").write_text("dist/", encoding="utf-8")
        self.save()
        self.assertEqual((self.root / ".gitignore").read_text(encoding="utf-8"), "dist/\n.env\n")

    def test_the_example_lists_the_key_empty_once_and_never_the_value(self):
        self.save()
        self.save()
        self.assertEqual((self.root / ".env.example").read_text(encoding="utf-8"), "%s=\n" % KEY)
        if os.name == "posix":  # shared files, unlike .env, are not made private
            for name in (".env.example", ".gitignore"):
                self.assertNotEqual(stat.S_IMODE((self.root / name).stat().st_mode), 0o600)
        (self.root / ".env.example").write_text("# keys\nOTHER=\n", encoding="utf-8")
        self.save()
        example = (self.root / ".env.example").read_text(encoding="utf-8")
        self.assertEqual(example, "# keys\nOTHER=\n%s=\n" % KEY)
        self.assertNotIn(SECRET, example)

    def test_a_env_file_git_already_tracks_is_refused_and_left_as_it_was(self):
        git_init(self.root)
        (self.root / ".env").write_text("A=1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", ".env"], check=True, capture_output=True)
        with self.assertRaises(envfile.EnvFileError) as caught:
            self.save()
        self.assertIn("git rm --cached .env", str(caught.exception))
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertEqual((self.root / ".env").read_text(encoding="utf-8"), "A=1\n")
        self.assertFalse((self.root / ".env.example").exists())

    def test_a_hard_kill_while_writing_leaves_the_value_in_no_file_git_would_commit(self):
        """Review #260 round 3: in a worktree (.git is a file) nothing beside .env may hold the value."""
        git_init(self.root)
        for args in (["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                     ["commit", "-q", "--allow-empty", "-m", "start"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)
        tree = self.root / "wt"
        subprocess.run(["git", "-C", str(self.root), "worktree", "add", "-q", str(tree)], check=True,
                       capture_output=True)
        self.assertTrue((tree / ".git").is_file())
        child = (
            "import os, sys; sys.path.insert(0, %r); import envfile\n"
            "real = os.replace\n"
            "os.replace = lambda a, b: os._exit(9) if str(b).endswith('.env') else real(a, b)\n"
            "os.fsync = lambda fd: os._exit(9)\n"
            "envfile.save(%r, %r, {\"AI_AGENCY_PLUGINS_DIR\": %r})\n" % (str(SKILL / "scripts"), KEY, SECRET, str(tree)))
        done = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 9, done.stderr)  # killed after the value was on its way to disk
        loose = subprocess.run(["git", "-C", str(tree), "ls-files", "--others", "--exclude-standard", "-z"],
                               capture_output=True, text=True, check=True).stdout.split("\0")
        for name in filter(None, loose):
            self.assertNotIn(SECRET, (tree / name).read_text(encoding="utf-8", errors="replace"), name)

    @unittest.skipUnless(hasattr(os, "symlink") and os.name == "posix", "symlinks")
    def test_a_env_that_links_to_another_file_is_replaced_never_written_through(self):
        """Review #260 round 4: .env -> .env.development (committed) must not receive the value."""
        git_init(self.root)
        target = self.root / ".env.development"
        target.write_text("A=1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.root), "add", ".env.development"], check=True, capture_output=True)
        os.symlink(".env.development", str(self.root / ".env"))
        self.save()
        self.assertEqual(target.read_text(encoding="utf-8"), "A=1\n")
        self.assertFalse((self.root / ".env").is_symlink())
        self.assertIn(SECRET, (self.root / ".env").read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "posix", "hard links")
    def test_a_hard_linked_env_leaves_the_other_name_untouched(self):
        other = self.root / "shared.env"
        other.write_text("A=1\n", encoding="utf-8")
        os.link(str(other), str(self.root / ".env"))
        self.save()
        self.assertEqual(other.read_text(encoding="utf-8"), "A=1\n")

    def test_a_write_that_fails_keeps_every_line_already_there(self):
        """Review #260 round 4: a full disk must not empty .env."""
        (self.root / ".env").write_text("OTHER=keep\n", encoding="utf-8")
        failing = OSError(28, "No space left on device")
        with mock.patch.object(envfile.os, "fsync", side_effect=failing), \
                mock.patch.object(envfile.os, "write", side_effect=failing):
            with self.assertRaises(envfile.EnvFileError):
                self.save()
        self.assertEqual((self.root / ".env").read_text(encoding="utf-8"), "OTHER=keep\n")

    def test_a_git_dir_on_another_drive_still_saves_and_a_leftover_stays_ignored(self):
        """Review #260: a worktree whose git dir is on another filesystem (rename cannot cross it)."""
        git_init(self.root)
        child = (
            "import os, sys; sys.path.insert(0, %r); import envfile\n"
            "envfile._same_device = lambda a, b: False\n"
            "real = os.replace\n"
            "def replace(a, b):\n"
            "    if str(b).endswith(os.sep + '.env'):\n"
            "        assert os.path.dirname(a) == os.path.dirname(b), 'staged on another drive'\n"
            "        os._exit(9)\n"
            "    real(a, b)\n"
            "os.replace = replace\n"
            "envfile.save(%r, %r, {\"AI_AGENCY_PLUGINS_DIR\": %r})\n" % (str(SKILL / "scripts"), KEY, SECRET, str(self.root)))
        done = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 9, done.stderr)
        loose = subprocess.run(["git", "-C", str(self.root), "ls-files", "--others", "--exclude-standard", "-z"],
                               capture_output=True, text=True, check=True).stdout.split("\0")
        for name in filter(None, loose):
            self.assertNotIn(SECRET, (self.root / name).read_text(encoding="utf-8", errors="replace"), name)
        with mock.patch.object(envfile, "_same_device", return_value=False):
            self.save()
        self.assertEqual(envfile.get(KEY, self.env(AI_AGENCY_PLUGINS_DIR=str(self.root))), SECRET)


class RepoFilesTests(unittest.TestCase):
    """#259: this repository ships the predefined .env.example and keeps .env out of git."""

    def test_gitignore_keeps_env_and_its_staged_writes_out(self):
        lines = [line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()]
        self.assertIn(".env", lines)
        self.assertIn(envfile.STAGED, lines)

    def test_the_example_lists_every_key_the_plugins_read_with_no_value(self):
        listed = envfile.parse((ROOT / ".env.example").read_text(encoding="utf-8"), warn=self.fail)
        self.assertEqual({k: v for k, v in listed.items() if v}, {}, "a value in .env.example")
        read = set()
        for source in (ROOT / "plugins").rglob("*.py"):
            if "tests" in source.parts:
                continue
            read.update(re.findall(r"\bAI_AGENCY_[A-Z0-9_]*[A-Z0-9]\b", source.read_text(encoding="utf-8")))
        wanted = {key for key in read if "_TEST_" not in key and key != envfile.ROOT_VARIABLE}
        self.assertIn("AI_AGENCY_MEMORY_URI", wanted)
        self.assertEqual(sorted(wanted - set(listed)), [], "keys a plugin reads that .env.example does not list")

    def test_no_env_file_is_committed(self):
        done = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, text=True, check=True)
        self.assertNotIn(".env", [name.lower() for name in done.stdout.split("\0")])


class BuildTests(unittest.TestCase):
    def test_memory_ships_its_own_copy_and_loads_it_from_the_build(self):
        plugin = load_plugin(ROOT / "plugins" / "memory")
        self.assertIn("project-env", [s.name for s in plugin.skills])
        target = {t.id: t for t in load_targets(ROOT / "targets")}["claude-code"]
        with tempfile.TemporaryDirectory() as tmp:
            build(plugin, target, Path(tmp))
            skills = Path(tmp) / "claude-code" / "memory" / "skills"
            self.assertTrue((skills / "project-env" / "scripts" / "envfile.py").is_file())
            code = "import memconfig; print(memconfig.envfile.__file__)"
            done = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r); %s"
                                   % (str(skills / "memory-keeping" / "scripts"), code)],
                                  capture_output=True, text=True, cwd=tmp, check=False)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(Path(done.stdout.strip()).resolve(),
                             (skills / "project-env" / "scripts" / "envfile.py").resolve())


if __name__ == "__main__":
    unittest.main()
