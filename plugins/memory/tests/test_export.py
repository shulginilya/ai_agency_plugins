#!/usr/bin/env python3
"""memory.py export: what the file holds, and that writing it never overwrites or leaves half a file (#169)."""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401
from helpers import FakeStore
import memexport
import memory
import records
import store as store_module

MINE, OTHER = "github.com/o/mine", "github.com/o/other"


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.target = self.dir / "memories.json"
        self.store = FakeStore()
        self.mine = memory.Memory(self.store, MINE)
        self.other = memory.Memory(self.store, OTHER)
        self.opened = mock.patch.object(memory, "open_memory",
                                        side_effect=lambda *a, **k: memory.Memory(self.store, MINE))
        self.opened.start()
        self.addCleanup(self.opened.stop)

    def export(self, *args, path=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = memory.main(["--dir", str(self.dir), "export", str(path or self.target), *args])
        return code, out.getvalue(), err.getvalue()

    def exported(self, *args):
        code, out, err = self.export(*args)
        self.assertEqual(code, 0, err)
        return json.loads(self.target.read_text(encoding="utf-8")), out

    def left(self):
        return sorted(p.name for p in self.dir.iterdir())


class ContentTests(Base):
    def test_every_own_and_crew_memory_is_written_in_full(self):
        body = "long " * 200 + "ünïcode 漢字\nsecond line"
        own = [self.mine.remember(title="Own %d" % n, body=body, tags=["t"])["_id"] for n in range(60)]
        wide = self.other.remember(title="Crew", body="from another project")
        self.other.share(wide["_id"], 1, "crew", approved=True)
        data, out = self.exported()
        self.assertEqual(sorted(m["id"] for m in data["memories"]), sorted(own + [wide["_id"]]))
        self.assertIn("exported 61 memories to %s" % self.target, out)
        by_id = {m["id"]: m for m in data["memories"]}
        self.assertEqual(by_id[own[0]], json.loads(json.dumps(records.full(self.store.docs[own[0]]))))
        self.assertEqual((by_id[own[0]]["body"], by_id[wide["_id"]]["project"]), (body, OTHER))
        self.assertEqual(sorted(data), ["exportedAt", "memories", "notice", "project"])
        self.assertEqual(data["project"], MINE)

    def test_only_a_named_roles_private_memories_are_added(self):
        shared = self.mine.remember(title="Project", body="x")["_id"]
        developer = self.mine.remember(title="Developer", body="x", agent="developer")["_id"]
        self.mine.remember(title="QA", body="x", agent="qa")
        self.other.remember(title="Elsewhere", body="x")
        self.other.remember(title="Elsewhere developer", body="x", agent="developer")
        self.assertEqual([m["id"] for m in self.exported()[0]["memories"]], [shared])
        self.target.unlink()
        found = self.exported("--agent", "developer")[0]["memories"]
        self.assertEqual(sorted(m["id"] for m in found), sorted([shared, developer]))

    def test_no_memories_gives_an_empty_list(self):
        data, out = self.exported()
        self.assertEqual(data["memories"], [])
        self.assertIn("exported 0 memories", out)

    def test_exporting_does_not_count_as_using_a_memory(self):
        doc = self.mine.remember(title="t", body="b")
        self.exported()
        self.assertIsNone(self.store.docs[doc["_id"]]["usedAt"])


class FileTests(Base):
    def setUp(self):
        super().setUp()
        self.mine.remember(title="t", body="b")

    def refused(self, code, phrase, **kwargs):
        got, out, err = self.export(**kwargs)
        self.assertEqual((got, out), (code, ""), err)
        self.assertIn(phrase, err)

    def test_an_existing_file_or_directory_is_left_as_it_was(self):
        self.target.write_text("keep me", encoding="utf-8")
        self.refused(2, "already exists")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "keep me")
        folder = self.dir / "folder"
        folder.mkdir()
        self.refused(2, "already exists", path=folder)
        self.assertEqual((self.left(), list(folder.iterdir())), (["folder", "memories.json"], []))

    @unittest.skipIf(os.name == "nt", "links need extra rights on Windows")
    def test_a_link_is_not_followed_even_when_it_points_nowhere(self):
        self.target.symlink_to(self.dir / "elsewhere.json")
        self.refused(2, "already exists")
        self.assertEqual(self.left(), ["memories.json"])

    def test_a_file_that_appears_while_writing_is_not_overwritten(self):
        real = os.fsync

        def late(handle):
            real(handle)
            self.target.write_text("someone else's", encoding="utf-8")

        with mock.patch.object(os, "fsync", late):
            self.refused(2, "already exists")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "someone else's")
        self.assertEqual(self.left(), ["memories.json"])

    def test_a_missing_folder_is_reported(self):
        self.refused(2, "cannot write", path=self.dir / "no" / "m.json")
        self.assertEqual(self.left(), [])

    def test_a_failed_write_leaves_nothing(self):
        with mock.patch.object(os, "fsync", side_effect=OSError(28, "No space left on device")):
            self.refused(2, "No space left on device")
        self.assertEqual(self.left(), [])

    def test_an_unavailable_database_leaves_nothing(self):
        with mock.patch.object(FakeStore, "everything",
                               side_effect=store_module.Unavailable("the database does not answer")):
            self.refused(1, "the database does not answer")
        self.assertEqual(self.left(), [])

    @unittest.skipIf(os.name == "nt", "Windows has no owner-only mode")
    def test_only_the_owner_can_read_it(self):
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        self.exported()
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertEqual(self.left(), ["memories.json"])

    def without_links(self):
        return mock.patch.object(os, "link", side_effect=OSError(1, "Operation not permitted"))

    @unittest.skipIf(os.name == "nt", "Windows renames instead of linking")
    def test_a_file_system_without_hard_links_still_gets_a_private_file(self):
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        with self.without_links():
            self.assertEqual(len(self.exported()[0]["memories"]), 1)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)
        self.assertEqual(self.left(), ["memories.json"])

    @unittest.skipIf(os.name == "nt", "Windows renames instead of linking")
    def test_without_hard_links_nothing_is_overwritten_or_left_half_written(self):
        with self.without_links():
            with mock.patch.object(os, "fsync", side_effect=[None, OSError(5, "Input/output error")]):
                self.refused(2, "Input/output error")
            self.assertEqual(self.left(), [])
            real = os.fsync

            def late(handle):
                real(handle)
                if not self.target.exists():
                    self.target.write_text("someone else's", encoding="utf-8")

            with mock.patch.object(os, "fsync", late):
                self.refused(2, "already exists")
        self.assertEqual(self.target.read_text(encoding="utf-8"), "someone else's")
        self.assertEqual(self.left(), ["memories.json"])

    def test_a_path_that_names_a_folder_is_refused_before_anything_is_read(self):
        start = os.getcwd()
        os.chdir(self.dir)  # a relative name that slipped through would land here
        self.addCleanup(os.chdir, start)
        home = {"HOME": str(self.dir), "USERPROFILE": str(self.dir)}
        with mock.patch.dict(os.environ, home), mock.patch.object(
                FakeStore, "everything", side_effect=AssertionError("read")):
            for name in ("backups/", "backups" + os.sep, "no/backups/", "backups/.", "..", "~/", ""):
                with self.subTest(name=name):
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = memory.main(["--dir", str(self.dir), "export", name])
                    self.assertEqual((code, out.getvalue()), (2, ""), err.getvalue())
                    self.assertIn("names a folder, not a file: nothing was written", err.getvalue())
        self.assertEqual(self.left(), [])

    def test_a_home_relative_path_is_expanded(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.dir), "USERPROFILE": str(self.dir)}):
            code, out, err = self.export(path="~/home.json")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.left(), ["home.json"])


class WarningTests(Base):
    """A file system may ignore the owner-only mode: the command says who else can read the file (#173)."""

    def setUp(self):
        super().setUp()
        self.mine.remember(title="t", body="b")

    def written_as(self, mode):
        """Export onto a file system that leaves the file with this mode."""
        real = memexport._publish

        def published(temp, path, data):
            real(temp, path, data)
            os.chmod(str(path), mode)

        if self.target.exists():
            self.target.unlink()
        with mock.patch.object(memexport, "_publish", published):
            code, out, err = self.export()
        self.assertEqual(code, 0, err)
        self.assertIn("exported 1 memory to %s" % self.target, out)
        return err

    @unittest.skipIf(os.name == "nt", "Windows has no such modes")
    def test_a_file_others_can_read_is_written_with_a_warning(self):
        for mode in (0o644, 0o640, 0o604, 0o620, 0o777):
            with self.subTest(mode=oct(mode)):
                self.assertIn("memory: warning: others may be able to read or change %s" % self.target,
                              self.written_as(mode))
                self.assertTrue(self.target.is_file())

    @unittest.skipIf(os.name == "nt", "Windows has no such modes")
    def test_an_owner_only_file_gets_no_warning(self):
        for mode in (0o600, 0o400):
            with self.subTest(mode=oct(mode)):
                self.assertEqual(self.written_as(mode), "")

    def test_on_windows_the_folder_decides_and_the_command_says_so(self):
        with mock.patch.object(memexport, "WINDOWS", True, create=True):
            code, _, err = self.export()
        self.assertEqual(code, 0, err)
        self.assertIn("memory: warning: Windows takes who can read %s from its folder" % self.target, err)

    def test_permissions_that_cannot_be_checked_are_reported_and_the_file_is_kept(self):
        with mock.patch.object(memexport, "WINDOWS", False, create=True), mock.patch.object(
                memexport, "_mode", side_effect=OSError(5, "Input/output error"), create=True):
            code, out, err = self.export()
        self.assertEqual(code, 0, err)
        self.assertIn("exported 1 memory", out)
        self.assertIn("memory: warning: cannot check who can read %s: Input/output error" % self.target, err)


@unittest.skipIf(os.name == "nt", "mounts are read on Linux")
class WindowsDriveTests(Base):
    """WSL mounts a Windows drive where Windows decides who reads a file, whatever mode Linux shows (#173)."""

    # as /proc/mounts writes them, the mount point left open
    DRIVES = (r"C:\134 %s 9p rw,noatime,aname=drvfs;path=C:\134;metadata;uid=1000 0 0",
              r"C: %s drvfs rw,noatime,metadata,umask=77 0 0",
              r"drvfsaC %s virtiofs rw,noatime 0 0")
    LINUX = "/dev/sdd / ext4 rw,relatime 0 0"

    def setUp(self):
        super().setUp()
        self.mine.remember(title="t", body="b")
        self.folder = Path(os.path.realpath(str(self.dir))) / "out"
        self.folder.mkdir()

    @staticmethod
    def written(point):
        return str(point).replace("\\", r"\134").replace(" ", r"\040")

    def warned(self, *lines, folder=None):
        table = self.dir / "mounts"
        table.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        target = (folder or self.folder) / "m.json"
        if target.exists():
            target.unlink()
        with mock.patch.object(memexport, "MOUNTS", str(table), create=True):
            code, _, err = self.export(path=target)
        self.assertEqual(code, 0, err)
        return err

    def test_a_windows_drive_is_warned_about_though_the_mode_looks_private(self):
        for drive in self.DRIVES:
            for point in (self.folder, self.folder.parent):
                with self.subTest(drive=drive, point=point):
                    err = self.warned(self.LINUX, drive % self.written(point))
                    self.assertIn("memory: warning: %s is on a Windows drive" % (self.folder / "m.json"), err)

    def test_the_deepest_mount_decides_wherever_the_table_lists_it(self):
        drive = self.DRIVES[0] % self.written(self.folder)
        self.assertIn("is on a Windows drive", self.warned(drive, self.LINUX))

    def test_a_linux_folder_and_other_mounts_get_no_warning(self):
        drive = self.DRIVES[0]
        for lines in (
                [self.LINUX],
                [self.LINUX, drive % self.written(str(self.folder) + "-other")],
                [self.LINUX, drive % self.written(str(self.folder)[:-1])],  # a name the folder only starts with
                [self.LINUX, "drivers %s 9p ro,aname=drivers;fmask=222 0 0" % self.written(self.folder)],
                [self.LINUX, "share %s virtiofs rw 0 0" % self.written(self.folder)],
                # a Linux file system mounted inside a drive, and one mounted over it
                [drive % self.written(self.folder.parent), "/dev/sde %s ext4 rw 0 0" % self.written(self.folder)],
                [drive % self.written(self.folder), "tmpfs %s tmpfs rw 0 0" % self.written(self.folder)],
                ["", "short line", "a b c"]):
            with self.subTest(lines=lines):
                self.assertEqual(self.warned(*lines), "")

    def test_a_mount_point_with_a_space_is_recognised(self):
        folder = self.folder / "my drive"
        folder.mkdir()
        err = self.warned(self.LINUX, self.DRIVES[0] % self.written(folder), folder=folder)
        self.assertIn("is on a Windows drive", err)

    def test_a_system_without_a_mount_table_gets_no_warning(self):
        with mock.patch.object(memexport, "MOUNTS", str(self.dir / "none"), create=True):
            code, _, err = self.export()
        self.assertEqual((code, err), (0, ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
