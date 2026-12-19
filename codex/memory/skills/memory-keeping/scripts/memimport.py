"""Read an export file back: all of it is checked before any of it is used."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import records

HEADER = ("notice", "project", "exportedAt", "memories")
SIZE_MAX = 50 * 1024 * 1024  # thousands of the largest memories; reading far more could exhaust this machine


class ImportRefused(records.RecordError):
    """The file cannot be imported. Nothing was written."""

    def __init__(self, path: Path, why: str) -> None:
        super().__init__("nothing was imported: %s: %s" % (path, why))


def _object(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        # the value a repeated name hides would never be checked
        raise ValueError("a name is repeated")
    return found


def _bytes(path: Path) -> bytes:
    try:
        # only a regular file: reading a device or a pipe may never end
        if not path.is_file():
            raise ImportRefused(path, "it is not a file")
        with path.open("rb") as stream:
            data = stream.read(SIZE_MAX + 1)
    except OSError as exc:
        raise ImportRefused(path, "cannot read it: %s" % (exc.strerror or exc))
    if len(data) > SIZE_MAX:
        raise ImportRefused(path, "it is larger than %d MB" % (SIZE_MAX // (1024 * 1024)))
    return data


def _parsed(path: Path, data: bytes) -> Any:
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise ImportRefused(path, "it is not an export: it cannot be read as JSON")


def read(path: Path) -> Tuple[List[Dict[str, Any]], str]:
    """The documents of every memory in the file, ready to store, and a code naming the bytes they came from.

    One bad entry refuses the whole file.
    """
    content = _bytes(path)
    data = _parsed(path, content)
    if not isinstance(data, dict) or set(data) != set(HEADER) or not isinstance(data["memories"], list):
        raise ImportRefused(path, "it is not an export made by /memory:export")
    try:
        records.check_text((key, data[key]) for key in HEADER[:-1])
    except records.RecordError as exc:
        raise ImportRefused(path, str(exc))
    docs: Dict[str, Dict[str, Any]] = {}
    for number, item in enumerate(data["memories"], 1):
        try:
            doc = records.from_export(item)
            if doc["_id"] in docs:
                raise records.RecordError("its id appears twice")
        except records.RecordError as exc:
            raise ImportRefused(path, "memory %d: %s" % (number, exc))
        docs[doc["_id"]] = doc
    return list(docs.values()), hashlib.sha256(content).hexdigest()
