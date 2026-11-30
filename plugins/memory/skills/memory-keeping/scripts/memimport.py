"""Read an export file back: all of it is checked before any of it is used."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import records

HEADER = ("notice", "project", "exportedAt", "memories")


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


def _load(path: Path) -> Any:
    try:
        # only a regular file: reading a device or a pipe may never end
        data = path.read_bytes() if path.is_file() else None
    except OSError as exc:
        raise ImportRefused(path, "cannot read it: %s" % (exc.strerror or exc))
    if data is None:
        raise ImportRefused(path, "it is not a file")
    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise ImportRefused(path, "it is not an export: it cannot be read as JSON")


def read(path: Path, project: Optional[str] = None) -> List[Dict[str, Any]]:
    """The documents of every memory in the file, ready to store. One bad entry refuses the whole file."""
    data = _load(path)
    if not isinstance(data, dict) or set(data) != set(HEADER) or not isinstance(data["memories"], list):
        raise ImportRefused(path, "it is not an export made by /memory:export")
    try:
        records.check_text((key, data[key]) for key in HEADER[:-1]
                           if not (key == "project" and data[key] == project))
    except records.RecordError as exc:
        raise ImportRefused(path, str(exc))
    docs: Dict[str, Dict[str, Any]] = {}
    for number, item in enumerate(data["memories"], 1):
        try:
            doc = records.from_export(item, project)
            if doc["_id"] in docs:
                raise records.RecordError("its id appears twice")
        except records.RecordError as exc:
            raise ImportRefused(path, "memory %d: %s" % (number, exc))
        docs[doc["_id"]] = doc
    return list(docs.values())
