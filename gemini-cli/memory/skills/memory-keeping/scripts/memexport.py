"""Write a new file for its owner alone: never over an existing one, never half of it, and say when the
file system or the platform cannot keep others out."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Optional

import records

WINDOWS = os.name == "nt"  # who reads a file there comes from its folder; the mode says nothing
MOUNTS = "/proc/mounts"


class ExportError(records.RecordError):
    """The file cannot be written. Nothing was left behind."""


def _exists(path: Path) -> ExportError:
    return ExportError("%s already exists: nothing was written" % path)


def refuse_existing(path: Path) -> None:
    # lexists: a link counts, even one that points nowhere
    if os.path.lexists(str(path)):
        raise _exists(path)


def refuse_folder(name: str) -> None:
    """Refuse a name that ends in a separator, ".", or "..": a path object would drop it and write a file."""
    if os.path.basename(name) in ("", ".", ".."):
        raise ExportError('"%s" names a folder, not a file: nothing was written' % name)


def _mode(path: Path) -> int:
    return os.stat(str(path)).st_mode


def _unescaped(point: str) -> str:
    """A mount point as the mount table writes it, with a space or backslash as three octal digits."""
    return re.sub(r"\\([0-7]{3})", lambda found: chr(int(found.group(1), 8)), point)


def _on_windows_drive(path: Path) -> bool:
    """Whether the file is on a Windows drive mounted into WSL, where Windows decides who reads it."""
    try:
        with open(MOUNTS, encoding="utf-8", errors="surrogateescape") as table:
            lines = table.read().split("\n")
    except OSError:
        return False  # no mount table, as on macOS
    folder = os.path.realpath(str(path.parent))
    longest, found = 0, False
    for line in lines:
        fields = line.split(" ")
        if len(fields) < 4:
            continue
        source, point, kind, options = fields[0], _unescaped(fields[1]), fields[2], fields[3]
        # the deepest mount holding the folder decides, and a later one covers an earlier one
        if len(point) >= longest and (folder == point or folder.startswith(point.rstrip("/") + "/")):
            longest = len(point)
            found = (kind == "drvfs" or (kind == "9p" and "aname=drvfs" in options)
                     or (kind == "virtiofs" and source.startswith("drvfs")))
    return found


def _who_else(path: Path) -> Optional[str]:
    """What to warn about a written file, or None when only its owner can open it."""
    if WINDOWS:
        return ("Windows takes who can read %s from its folder, not from this command: check the folder is private"
                % path)
    try:
        mode = _mode(path)
    except OSError as exc:
        return "cannot check who can read %s: %s" % (path, exc.strerror or exc)
    if mode & 0o077:
        return ("others may be able to read or change %s: its file system did not keep the owner-only permission, "
                "as /mnt/c in WSL does not. Move it somewhere private, or delete it when you are done" % path)
    if _on_windows_drive(path):
        return ("%s is on a Windows drive, where Windows decides who can read it whatever Linux permissions show: "
                "check the folder is private" % path)
    return None


def _fill(handle: int, data: bytes) -> None:
    with os.fdopen(handle, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _publish(temp: str, path: Path, data: bytes) -> None:
    """Give the finished file its name. Every way here refuses a name that is taken."""
    if os.name == "nt":
        os.rename(temp, str(path))
        return
    try:
        os.link(temp, str(path))
    except FileExistsError:
        raise
    except OSError:
        # this file system has no hard links: create the file only if it is not there
        handle = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            _fill(handle, data)
        except BaseException:
            os.unlink(str(path))
            raise


def write_new(path: Path, text: str) -> Optional[str]:
    """Write the file. Returns a warning when others may be able to open it, else None."""
    refuse_existing(path)
    data = text.encode("utf-8")
    try:
        # mkstemp makes it readable by its owner only
        handle, temp = tempfile.mkstemp(dir=str(path.parent), prefix=".memory-export-", suffix=".tmp")
        try:
            _fill(handle, data)
            _publish(temp, path, data)
        finally:
            if os.path.lexists(temp):
                os.unlink(temp)
    except FileExistsError:
        raise _exists(path)
    except OSError as exc:
        raise ExportError("cannot write %s: %s" % (path, exc.strerror or exc))
    return _who_else(path)
