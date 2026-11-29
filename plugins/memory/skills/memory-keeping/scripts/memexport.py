"""Write a new file that only its owner can read: never over an existing one, and never half of it."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import records


class ExportError(records.RecordError):
    """The file cannot be written. Nothing was left behind."""


def _exists(path: Path) -> ExportError:
    return ExportError("%s already exists: nothing was written" % path)


def refuse_existing(path: Path) -> None:
    # lexists: a link counts, even one that points nowhere
    if os.path.lexists(str(path)):
        raise _exists(path)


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


def write_new(path: Path, text: str) -> None:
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
