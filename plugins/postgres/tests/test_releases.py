"""Releases (#331): what /postgres:seed publishes, checked without a database."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(ROOT / "plugins" / "_shared" / "skills" / "registry" / "scripts"))
import releases  # noqa: E402

GIT = shutil.which("git")


# every file is written as bytes: write_text would give it CRLF on Windows
def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "XDG_"))}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_NOSYSTEM="1", HOME=str(cwd))
    done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=env)
    if done.returncode != 0:
        raise AssertionError("git %s: %s" % (" ".join(args), done.stderr))
    return done.stdout.strip()


def published_repo(root: Path) -> Path:
    """A git repository on main, clean and in sync with its origin, holding plugins/, targets/ and tools/."""
    repo = root / "repo"
    (repo / "plugins" / "a").mkdir(parents=True)
    (repo / "plugins" / "a" / "x.txt").write_bytes(("x\n").encode("utf-8"))
    (repo / "targets").mkdir()
    (repo / "tools").mkdir()
    (repo / "README.md").write_bytes(("r\n").encode("utf-8"))
    git(repo.parent, "init", "-q", "-b", "main", str(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "one")
    git(root, "clone", "-q", "--bare", str(repo), str(root / "origin.git"))
    git(repo, "remote", "add", "origin", str(root / "origin.git"))
    git(repo, "fetch", "-q", "origin")
    git(repo, "branch", "-q", "--set-upstream-to", "origin/main")
    git(repo, "remote", "set-head", "origin", "main")
    return repo


class TreeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, data=b"x"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_every_file_is_kept_by_its_forward_slash_path_and_bytecode_is_left_out(self):
        self.write(".claude-plugin/plugin.json", b"{}")
        self.write("skills/s/SKILL.md", "caf\u00e9\n".encode("utf-8"))
        self.write("skills/s/scripts/__pycache__/a.cpython-312.pyc")
        self.write("skills/s/scripts/old.pyc")
        files = releases.tree_files(self.root)
        self.assertEqual(sorted(files), [".claude-plugin/plugin.json", "skills/s/SKILL.md"])
        self.assertEqual(files["skills/s/SKILL.md"].content, "caf\u00e9\n".encode("utf-8"))

    @unittest.skipIf(os.name == "nt", "no executable bit on Windows")
    def test_the_executable_bit_is_kept(self):
        os.chmod(self.write("run.sh"), 0o755)
        self.write("plain.txt")
        files = releases.tree_files(self.root)
        self.assertEqual((files["run.sh"].executable, files["plain.txt"].executable), (True, False))

    def test_the_content_hash_covers_paths_bytes_and_the_executable_bit_and_not_order(self):
        one = {"a": releases.File(b"1", False), "b": releases.File(b"2", False)}
        same = {"b": releases.File(b"2", False), "a": releases.File(b"1", False)}
        self.assertEqual(releases.content_hash(one), releases.content_hash(same))
        for changed in ({"a": releases.File(b"1", False), "c": releases.File(b"2", False)},
                        {"a": releases.File(b"1", False), "b": releases.File(b"3", False)},
                        {"a": releases.File(b"1", True), "b": releases.File(b"2", False)},
                        {"a": releases.File(b"1", False)}):
            self.assertNotEqual(releases.content_hash(one), releases.content_hash(changed))
        self.assertRegex(releases.content_hash(one), r"^[0-9a-f]{64}$")

    def test_text_is_kept_for_search_and_a_binary_file_has_none(self):
        self.assertEqual(releases.File("\u00e9".encode("utf-8"), False).body, "\u00e9")
        self.assertIsNone(releases.File(b"\xff\xfe\x00", False).body)
        self.assertIsNone(releases.File(b"a\x00b", False).body, "a NUL byte cannot go in a Postgres text column")

    def test_a_long_line_is_cut_around_the_match(self):
        line = "a" * 500 + "Needle" + "b" * 500
        cut = releases.snippet(line, "needle")
        self.assertEqual(len(cut), 200)
        self.assertIn("Needle", cut)
        self.assertEqual(releases.snippet("  short Needle  ", "needle"), "short Needle")
        self.assertTrue(releases.snippet("Needle" + "x" * 300, "needle").startswith("Needle"))
        self.assertTrue(releases.snippet("x" * 300 + "Needle", "needle").endswith("Needle"))


@unittest.skipIf(GIT is None, "git is not installed")
class SourceTest(unittest.TestCase):
    """A release comes only from a checkout whose build is what the default branch holds."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.repo = published_repo(self.root)

    def test_a_clean_default_branch_in_sync_with_origin_gives_its_commit(self):
        commit, why = releases.release_source(self.repo)
        self.assertIsNone(why)
        self.assertEqual(commit, git(self.repo, "rev-parse", "HEAD"))
        self.assertRegex(commit, r"^[0-9a-f]{40}$")

    def test_a_change_the_build_reads_stops_it(self):
        (self.repo / "plugins" / "a" / "x.txt").write_bytes(("changed\n").encode("utf-8"))
        commit, why = releases.release_source(self.repo)
        self.assertIsNone(commit)
        self.assertIn("uncommitted", why)

    def test_an_untracked_file_under_plugins_stops_it(self):
        (self.repo / "plugins" / "a" / "new.md").write_bytes(("n\n").encode("utf-8"))
        self.assertIn("uncommitted", releases.release_source(self.repo)[1])

    def test_a_change_outside_what_the_build_reads_does_not(self):
        (self.repo / "README.md").write_bytes(("edited\n").encode("utf-8"))
        self.assertIsNone(releases.release_source(self.repo)[1])

    def test_another_branch_stops_it(self):
        git(self.repo, "checkout", "-q", "-b", "7-feat-x")
        commit, why = releases.release_source(self.repo)
        self.assertIsNone(commit)
        self.assertIn("main", why)

    def test_a_commit_origin_does_not_have_stops_it(self):
        (self.repo / "plugins" / "a" / "x.txt").write_bytes(("ahead\n").encode("utf-8"))
        git(self.repo, "commit", "-q", "-am", "local only")
        commit, why = releases.release_source(self.repo)
        self.assertIsNone(commit)
        self.assertIn("origin", why)

    def test_a_checkout_behind_origin_stops_it(self):
        other = self.root / "other"
        git(self.root, "clone", "-q", str(self.root / "origin.git"), str(other))
        (other / "plugins" / "a" / "x.txt").write_bytes(("newer\n").encode("utf-8"))
        git(other, "commit", "-q", "-am", "newer")
        git(other, "push", "-q", "origin", "main")
        git(self.repo, "fetch", "-q", "origin")
        commit, why = releases.release_source(self.repo)
        self.assertIsNone(commit)
        self.assertIn("behind origin", why)

    def test_a_folder_that_is_not_a_checkout_stops_it(self):
        plain = self.root / "plain"
        plain.mkdir()
        commit, why = releases.release_source(plain)
        self.assertIsNone(commit)
        self.assertIn("git", why)


@unittest.skipIf(GIT is None, "git is not installed")
class BuildTest(unittest.TestCase):
    """The real repository's build of its HEAD commit, as `apkit install` would place it."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True,
                                  check=True).stdout.strip()
        cls.built = releases.collect(ROOT, cls.head)
        source = cls.tmp / "source"
        source.mkdir()
        archive = subprocess.run(["git", "archive", "--format=tar", cls.head, "plugins", "targets", "tools"],
                                 cwd=str(ROOT), capture_output=True, check=True).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(str(source))
        cls.source = source
        cls.reference = cls.tmp / "dist"
        done = subprocess.run([sys.executable, "-m", "tools.apkit", "--root", str(source), "build", "--target",
                               "claude-code", "--dist-dir", str(cls.reference), "--skip-validate"],
                              cwd=str(source), capture_output=True, text=True)
        assert done.returncode == 0, done.stdout + done.stderr

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def test_every_plugin_has_a_release_with_its_version_and_the_build_byte_for_byte(self):
        plugins = sorted(d.name for d in (ROOT / "plugins").iterdir()
                         if d.is_dir() and not d.name.startswith("_") and (d / "plugin.json").is_file())
        self.assertEqual(sorted(self.built), plugins)
        for name, release in self.built.items():
            with self.subTest(plugin=name):
                expected = releases.tree_files(self.reference / "claude-code" / name)
                self.assertEqual(release.files, expected)
                self.assertEqual(release.version, releases.manifest_version(self.source / "plugins" / name / "plugin.json"))
                self.assertEqual((release.target, release.source_commit), ("claude-code", self.head))
                self.assertEqual(release.content_hash, releases.content_hash(expected))

    def test_the_placements_are_the_targets_user_install(self):
        placements = next(iter(self.built.values())).placements
        self.assertEqual(placements, [{"component": "__bundle__", "dest": "~/.claude/skills/{plugin}", "mode": "bundle"}])



@unittest.skipIf(GIT is None, "git is not installed")
class CommitBuildTest(unittest.TestCase):
    """A release is the commit's files, never what else the working tree holds."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.repo = published_repo(self.root)
        shutil.copy2(str(ROOT / "targets" / "claude-code.json"), str(self.repo / "targets" / "claude-code.json"))
        self.commit()

    def commit(self):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "more")
        return git(self.repo, "rev-parse", "HEAD")

    def fake_build(self, body):
        apkit = self.repo / "tools" / "apkit"
        apkit.mkdir(parents=True, exist_ok=True)
        (apkit / "__init__.py").write_bytes(("").encode("utf-8"))
        (apkit / "__main__.py").write_bytes((body).encode("utf-8"))

    def test_a_build_that_exits_non_zero_is_a_release_error_with_its_last_line(self):
        self.fake_build("import sys\nprint('first')\nprint('the build broke here')\nsys.exit(1)\n")
        commit = self.commit()
        with self.assertRaises(releases.ReleaseError) as caught:
            releases.collect(self.repo, commit)
        self.assertIn("the build broke here", str(caught.exception))

    def test_an_ignored_or_uncommitted_file_is_not_built(self):
        # a build that copies plugins/ as it finds it, as apkit's copytree does
        self.fake_build("import shutil, sys\nargs = sys.argv\nroot, dist = args[args.index('--root') + 1], "
                        "args[args.index('--dist-dir') + 1]\nshutil.copytree(root + '/plugins/a', dist + "
                        "'/claude-code/a')\n")
        (self.repo / ".gitignore").write_bytes((".env\n").encode("utf-8"))
        (self.repo / "plugins" / "a" / "plugin.json").write_bytes(('{"version": "1.0.0"}').encode("utf-8"))
        commit = self.commit()
        (self.repo / "plugins" / "a" / ".env").write_bytes(("SECRET=1\n").encode("utf-8"))
        (self.repo / "plugins" / "a" / "x.txt").write_bytes(("not committed\n").encode("utf-8"))
        built = releases.collect(self.repo, commit)
        self.assertEqual(sorted(built["a"].files), ["plugin.json", "x.txt"])
        self.assertEqual(built["a"].files["x.txt"].content, b"x\n")

    def test_line_endings_are_the_commits_whatever_git_is_set_to_convert(self):
        self.fake_build("import shutil, sys\nargs = sys.argv\nroot, dist = args[args.index('--root') + 1], "
                        "args[args.index('--dist-dir') + 1]\nshutil.copytree(root + '/plugins/a', dist + "
                        "'/claude-code/a')\n")
        (self.repo / "plugins" / "a" / "plugin.json").write_bytes(('{"version": "1.0.0"}').encode("utf-8"))
        commit = self.commit()
        # what Git for Windows sets system-wide: LF in the commit, CRLF written out
        converting = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "true",
                      "GIT_CONFIG_KEY_1": "core.eol", "GIT_CONFIG_VALUE_1": "crlf"}
        with mock.patch.dict(os.environ, converting):
            built = releases.collect(self.repo, commit)
        self.assertEqual(built["a"].files["x.txt"].content, b"x\n")

    @unittest.skipIf(os.name == "nt", "no executable bit on Windows")
    def test_the_executable_bit_is_the_commits_not_the_working_trees(self):
        self.fake_build("import shutil, sys\nargs = sys.argv\nroot, dist = args[args.index('--root') + 1], "
                        "args[args.index('--dist-dir') + 1]\nshutil.copytree(root + '/plugins/a', dist + "
                        "'/claude-code/a')\n")
        (self.repo / "plugins" / "a" / "plugin.json").write_bytes(('{"version": "1.0.0"}').encode("utf-8"))
        run = self.repo / "plugins" / "a" / "run.sh"
        run.write_bytes(("echo\n").encode("utf-8"))
        os.chmod(str(run), 0o755)
        commit = self.commit()
        os.chmod(str(run), 0o644)
        os.chmod(str(self.repo / "plugins" / "a" / "x.txt"), 0o755)
        built = releases.collect(self.repo, commit)
        self.assertEqual((built["a"].files["run.sh"].executable, built["a"].files["x.txt"].executable), (True, False))

    def test_a_missing_target_is_a_release_error(self):
        (self.repo / "targets" / "claude-code.json").unlink()
        commit = self.commit()
        with self.assertRaises(releases.ReleaseError):
            releases.collect(self.repo, commit)


if __name__ == "__main__":
    unittest.main()
