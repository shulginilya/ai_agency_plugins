#!/usr/bin/env python3
"""check.py --from-db without a database: the comparison, the checks before a write, the install, the refusals."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "plugin-freshness" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check  # noqa: E402
import dbinstall  # noqa: E402

PLACEMENTS = [{"component": "__bundle__", "dest": "~/.claude/skills/{plugin}", "mode": "bundle"}]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(files):
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(json.dumps([path, sha(files[path][1]), files[path][0]]).encode("utf-8") + b"\n")
    return digest.hexdigest()


class Store:
    """Releases as the database would hold them: {plugin: (Release, {path: (sha, exec, bytes)})}."""

    def __init__(self) -> None:
        self.releases = {}
        self.next_id = 1
        self.roles = {"alpha": "Developer"}

    def publish(self, plugin, version, files, placements=None):
        """files: {path: (executable, bytes)}; a plugin.json with the version is added."""
        files = dict(files)
        files[".claude-plugin/plugin.json"] = (False, json.dumps({"name": plugin, "version": version}).encode())
        release = dbinstall.Release(self.next_id, plugin, version, "a" * 40, content_hash(files),
                                    placements if placements is not None else PLACEMENTS,
                                    {p: (sha(b), x) for p, (x, b) in files.items()})
        self.next_id += 1
        self.releases[plugin] = (release, {p: (sha(b), x, b) for p, (x, b) in files.items()})
        return release

    def tamper(self, plugin, path, data):
        release, stored = self.releases[plugin]
        stored[path] = (stored[path][0], stored[path][1], data)

    @contextlib.contextmanager
    def patched(self):
        by_id = {r.id: files for r, files in self.releases.values()}

        @contextlib.contextmanager
        def reading(env=os.environ):
            yield self

        with mock.patch.object(dbinstall, "reading", reading), \
                mock.patch.object(dbinstall, "newest", lambda c: sorted(
                    (r for r, _ in self.releases.values()), key=lambda r: r.plugin)), \
                mock.patch.object(dbinstall, "contents", lambda c, rid: by_id[rid]), \
                mock.patch.object(dbinstall, "crew_roles", lambda c: dict(self.roles) if self.roles else None):
            yield


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.skills = self.root / "home" / ".claude" / "skills"
        self.skills.mkdir(parents=True)
        self.store = Store()

    def run_check(self, *args, skills=None, default=None):
        out = io.StringIO()
        with self.store.patched(), redirect_stdout(out):
            code = dbinstall.run(skills or self.skills, default or self.skills, "--update" in args)
        return code, out.getvalue()

    def tree(self, folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    def release_tree(self, plugin):
        return {p: b for p, (_, _, b) in self.store.releases[plugin][1].items()}


class ReportTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.store.publish("alpha", "1.0.0", {"skills/a/SKILL.md": (False, b"alpha\n")})
        self.store.publish("beta", "2.0.0", {"run.sh": (True, b"#!/bin/sh\n")})
        self.store.publish("gamma", "0.1.0", {"x.txt": (False, b"x")})

    def install_exact(self, plugin):
        for path, data in self.release_tree(plugin).items():
            target = self.skills / plugin / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    def test_each_release_is_up_to_date_stale_or_not_installed(self):
        self.install_exact("alpha")
        self.install_exact("beta")
        (self.skills / "beta" / "run.sh").write_bytes(b"#!/bin/sh\necho changed\n")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("Source: the database's newest releases for claude-code (3 plugins, from aaaaaaa).", out)
        self.assertIn("| alpha | yes: Developer | 1.0.0 | 1.0.0 | identical | up to date |", out)
        self.assertIn("| beta | no | 2.0.0 | 2.0.0 | differs | stale |", out)
        self.assertIn("| gamma | no | - | 0.1.0 | - | not installed |", out)
        self.assertIn("1 of 2 installed stale: beta. Not installed: gamma.", out)
        self.assertIn("Crew: 1 (alpha); not crew: 1 (beta).", out)
        self.assertIn("- beta: run.sh", out)

    def test_all_installed_up_to_date_exits_0(self):
        for name in ("alpha", "beta", "gamma"):
            self.install_exact(name)
        code, out = self.run_check()
        self.assertEqual(code, 0, out)
        self.assertIn("All 3 installed up to date.", out)

    def test_another_version_is_stale_even_with_the_same_files(self):
        self.install_exact("alpha")
        (self.skills / "alpha" / ".claude-plugin" / "plugin.json").write_bytes(b'{"version": "0.9.0"}')
        code, out = self.run_check()
        self.assertIn("| alpha | yes: Developer | 0.9.0 | 1.0.0 | differs | stale |", out)

    def test_bytecode_in_the_install_is_ignored(self):
        self.install_exact("alpha")
        (self.skills / "alpha" / "skills" / "a" / "__pycache__").mkdir()
        (self.skills / "alpha" / "skills" / "a" / "__pycache__" / "m.cpython-310.pyc").write_bytes(b"\0")
        (self.skills / "alpha" / "skills" / "a" / "__pycache__" / "notes.txt").write_bytes(b"cache")
        (self.skills / "alpha" / "x.pyc").write_bytes(b"\0")
        _, out = self.run_check()
        self.assertIn("| alpha | yes: Developer | 1.0.0 | 1.0.0 | identical | up to date |", out)

    def test_without_a_crew_in_the_registry_the_column_is_unknown(self):
        self.store.roles = {}
        self.install_exact("alpha")
        _, out = self.run_check()
        self.assertIn("| alpha | ? | 1.0.0 |", out)
        self.assertIn("The registry has no default crew, so the Crew column is unknown.", out)
        self.assertNotIn("Crew: ", out)

    def test_no_release_at_all_says_so(self):
        self.store.releases = {}
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("The database holds no release for claude-code.", out)

    def test_without_update_nothing_is_written(self):
        before = self.tree(self.skills)
        self.run_check()
        self.assertEqual(self.tree(self.skills), before)
        self.assertEqual(list(self.skills.iterdir()), [])


class VerifyTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.release = self.store.publish("alpha", "1.0.0", {"a.txt": (False, b"a"), "bin/x": (True, b"x")})

    def files(self):
        return self.store.releases["alpha"][1]

    def test_a_good_release_passes(self):
        good = dbinstall.verified(self.release, self.files())
        self.assertEqual(good["bin/x"], (True, b"x"))

    def test_bytes_that_do_not_match_their_hash_are_refused(self):
        self.store.tamper("alpha", "a.txt", b"evil")
        with self.assertRaisesRegex(dbinstall.Refused, "stored bytes of a.txt do not match its SHA-256"):
            dbinstall.verified(self.release, self.files())

    def test_a_release_whose_content_hash_differs_is_refused(self):
        wrong = self.release._replace(content_hash="0" * 64)
        with self.assertRaisesRegex(dbinstall.Refused, "content hash"):
            dbinstall.verified(wrong, self.files())

    def test_a_changed_executable_bit_breaks_the_content_hash(self):
        files = dict(self.files())
        sha_, _, data = files["a.txt"]
        files["a.txt"] = (sha_, True, data)
        with self.assertRaisesRegex(dbinstall.Refused, "content hash"):
            dbinstall.verified(self.release, files)

    def test_a_file_the_release_does_not_list_is_refused(self):
        files = dict(self.files(), **{"extra": (sha(b"e"), False, b"e")})
        with self.assertRaisesRegex(dbinstall.Refused, "not the files it lists"):
            dbinstall.verified(self.release, files)

    def test_paths_that_leave_the_bundle_are_refused(self):
        for bad in ("../x", "/etc/x", "a/../../x", "a\\b", "a//b", "C:/x", "skills/D:/x", "skills/D:x"):
            files = {bad: (sha(b"x"), False, b"x")}
            release = self.release._replace(files={bad: (sha(b"x"), False)}, content_hash=content_hash({bad: (False, b"x")}))
            with self.subTest(path=bad), self.assertRaisesRegex(dbinstall.Refused, "leaves the bundle"):
                dbinstall.verified(release, files)

    def test_only_one_bundle_placement_into_the_skills_dir_is_made(self):
        home = Path(os.path.expanduser("~/.claude/skills"))
        self.assertEqual(dbinstall.bundle_dest(self.release, home), home / "alpha")
        for placements in ([], [{"component": "skills", "dest": ".claude/skills", "mode": "children"}],
                           PLACEMENTS + PLACEMENTS,
                           [{"component": "__bundle__", "dest": "/tmp/elsewhere/{plugin}", "mode": "bundle"}],
                           {"not": "a list"}):
            with self.subTest(placements=placements), self.assertRaises(dbinstall.Refused):
                dbinstall.bundle_dest(self.release._replace(placements=placements), home)


class UpdateTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.store.publish("alpha", "1.0.0", {"skills/a/SKILL.md": (False, b"alpha\n"),
                                              "skills/a/scripts/run.py": (True, b"print(1)\n")})
        self.store.publish("beta", "2.0.0", {"b.txt": (False, b"new\n")})
        (self.skills / "beta").mkdir()
        (self.skills / "beta" / "b.txt").write_bytes(b"old\n")
        (self.skills / "beta" / "gone.txt").write_bytes(b"removed in the release\n")
        self.home = mock.patch.dict(os.environ, {"HOME": str(self.root / "home"),
                                                 "USERPROFILE": str(self.root / "home")})
        self.home.start()
        self.addCleanup(self.home.stop)

    def update(self):
        return self.run_check("--update")

    def test_stale_and_missing_plugins_become_identical_to_their_releases(self):
        code, out = self.update()
        self.assertEqual(code, 0, out)
        self.assertIn("Updated: beta 2.0.0.", out)
        self.assertIn("Installed: alpha 1.0.0.", out)
        self.assertIn("After the update:", out)
        self.assertIn("All 2 installed up to date.", out)
        self.assertIn("Run /reload-plugins to load the updated and new plugins in this session.", out)
        for name in ("alpha", "beta"):
            self.assertEqual(self.tree(self.skills / name), self.release_tree(name))
        self.assertEqual(sorted(p.name for p in self.skills.iterdir()), ["alpha", "beta"])  # no staging left

    @unittest.skipIf(os.name == "nt", "no executable bit on Windows")
    def test_the_executable_bit_comes_from_the_release(self):
        self.update()
        self.assertTrue(os.access(str(self.skills / "alpha" / "skills" / "a" / "scripts" / "run.py"), os.X_OK))
        self.assertFalse(os.access(str(self.skills / "alpha" / "skills" / "a" / "SKILL.md"), os.X_OK))

    def test_a_second_run_changes_nothing(self):
        self.update()
        stamps = {p: p.stat().st_mtime_ns for p in self.skills.rglob("*")}
        code, out = self.update()
        self.assertEqual(code, 0, out)
        self.assertNotIn("Updated:", out)
        self.assertNotIn("Installed:", out)
        self.assertNotIn("After the update:", out)
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.skills.rglob("*")}, stamps)

    def test_a_tampered_release_is_refused_and_nothing_of_it_is_written(self):
        self.store.tamper("beta", "b.txt", b"evil\n")
        before = self.tree(self.skills / "beta")
        code, out = self.update()
        self.assertEqual(code, 1)
        self.assertIn("Failed: beta: refused release 2: the stored bytes of b.txt do not match its SHA-256; "
                      "nothing of it was written", out)
        self.assertIn("Installed: alpha 1.0.0.", out)
        self.assertEqual(self.tree(self.skills / "beta"), before)
        self.assertIn("| beta | no | ? | 2.0.0 | differs | stale |", out.split("After the update:")[1])

    def test_a_refused_new_plugin_leaves_no_folder(self):
        self.store.tamper("alpha", "skills/a/SKILL.md", b"evil\n")
        self.update()
        self.assertFalse((self.skills / "alpha").exists())
        self.assertEqual(sorted(p.name for p in self.skills.iterdir()), ["beta"])

    def test_a_write_that_fails_part_way_keeps_the_old_install(self):
        before = self.tree(self.skills / "beta")
        real = Path.write_bytes

        def failing(path, data):
            if path.name == "plugin.json":
                raise OSError("disk full")
            return real(path, data)

        with mock.patch.object(Path, "write_bytes", failing):
            code, out = self.update()
        self.assertEqual(code, 1)
        self.assertIn("Failed: beta: could not write it (disk full); the old install is kept", out)
        self.assertEqual(self.tree(self.skills / "beta"), before)
        self.assertEqual(sorted(p.name for p in self.skills.iterdir()), ["beta"])  # no staging left

    def test_a_swap_that_fails_puts_the_old_install_back(self):
        before = self.tree(self.skills / "beta")
        real = os.replace

        def failing(src, dst):
            if Path(src).name.startswith(".beta.from-db-"):
                raise OSError("rename refused")
            return real(src, dst)

        with mock.patch.object(dbinstall.os, "replace", failing):
            code, out = self.update()
        self.assertEqual(code, 1)
        self.assertIn("Failed: beta: could not write it (rename refused); the old install is kept", out)
        self.assertEqual(self.tree(self.skills / "beta"), before)
        self.assertEqual(sorted(p.name for p in self.skills.iterdir()), ["alpha", "beta"])

    def test_only_the_default_skills_dir_is_written(self):
        other = self.root / "other"
        other.mkdir()
        code, out = self.run_check("--update", skills=other, default=self.skills)
        self.assertEqual(code, 1)
        self.assertIn("Not updating: the skills dir %s is not %s" % (other, self.skills), out)
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(sorted(p.name for p in self.skills.iterdir()), ["beta"])


class CommandLineTests(unittest.TestCase):
    """The real script, with no database connected: it says so, exits 2 and writes nothing."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "home" / ".claude" / "skills").mkdir(parents=True)
        (self.root / "plugins").mkdir()  # an ai_agency_plugins folder with no .env
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_")}
        self.env.update(HOME=str(self.root / "home"), USERPROFILE=str(self.root / "home"),
                        XDG_CONFIG_HOME=str(self.root / "config"), XDG_DATA_HOME=str(self.root / "data"),
                        AI_AGENCY_PLUGINS_DIR=str(self.root / "plugins"))

    def run_script(self, *args, **env):
        return subprocess.run([sys.executable, str(SCRIPTS / "check.py"), "--from-db", *args],
                              cwd=str(self.root), capture_output=True, text=True, encoding="utf-8",
                              env=dict(self.env, **env), stdin=subprocess.DEVNULL, timeout=120)

    def written(self):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*")
                      if "__pycache__" not in p.parts)

    def test_no_database_exits_2_and_writes_nothing(self):
        before = self.written()
        done = self.run_script("--update")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("Not checked: no database is connected yet."), done.stdout)
        self.assertIn("pg_setup.py", done.stdout)
        self.assertIn("Nothing was written.", done.stdout)
        self.assertNotIn("|", done.stdout)
        self.assertEqual(self.written(), before)

    def test_a_connection_string_that_fails_is_never_printed(self):
        done = self.run_script("--update",
                               AI_AGENCY_PG_URI="postgresql://someone:pa55-s3cr3t@127.0.0.1:1/nothing")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("Not checked: "), done.stdout)
        self.assertNotIn("pa55-s3cr3t", done.stdout + done.stderr)
        self.assertNotIn("postgresql://", done.stdout + done.stderr)

    def test_it_runs_outside_any_git_repository(self):
        done = self.run_script()
        self.assertNotIn("not the plugins repo", done.stdout)
        self.assertEqual(done.returncode, 2)

    def test_without_from_db_the_repo_check_is_unchanged(self):
        done = subprocess.run([sys.executable, str(SCRIPTS / "check.py")], cwd=str(self.root), capture_output=True,
                              text=True, encoding="utf-8", env=self.env, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(done.returncode, 2)
        self.assertIn("is not the plugins repo (no tools/apkit)", done.stdout)


class DocsTests(unittest.TestCase):
    def test_the_command_skill_and_plugin_describe_from_db(self):
        command = (PLUGIN / "commands" / "check.md").read_text(encoding="utf-8")
        skill = (SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8")
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertIn("--from-db", command)
        self.assertIn("--from-db", skill)
        self.assertIn("postgres-layer", manifest["shared_skills"])
        self.assertIn("project-env", manifest["shared_skills"])
        self.assertIn('"--from-db"', Path(check.__file__).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
