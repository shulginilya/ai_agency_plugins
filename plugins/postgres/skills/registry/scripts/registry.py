#!/usr/bin/env python3
"""The registry's records: skills, agents, roles and crews, each checked against its JSON Schema.

    registry.py check <skill|agent|role|crew> <file.json>

Exit 0 when the record is valid; exit 1 with each problem's field path (e.g. "/roles/0/member:
required") when it is not. The schemas are plain draft 2020-12 files in ../schemas, so any JSON
Schema tool can use them too. The tables they describe live in the Postgres schema `registry`
(../migrations), applied by /postgres:setup.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
SCHEMAS = HERE.parent / "schemas"
MIGRATIONS = HERE.parent / "migrations"
SCHEMA = "registry"
KINDS = ("skill", "agent", "role", "crew")


def _layer() -> Any:
    """The postgres-layer skill's validator: beside this skill once built, in _shared in the source."""
    for scripts in (HERE.parent.parent / "postgres-layer" / "scripts",
                    HERE.parents[3] / "_shared" / "skills" / "postgres-layer" / "scripts"):
        if (scripts / "jsonschema_lite.py").is_file():
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            import jsonschema_lite  # noqa: E402  (loaded by path: it ships in the postgres-layer skill)
            return jsonschema_lite
    raise ImportError("the postgres-layer skill is missing beside the registry skill: reinstall the plugin")


jsonschema_lite = _layer()
Invalid = jsonschema_lite.Invalid


def schema(kind: str) -> Dict[str, Any]:
    if kind not in KINDS:
        raise ValueError("no such kind %r: use one of %s" % (kind, ", ".join(KINDS)))
    return jsonschema_lite.load(SCHEMAS / ("%s.json" % kind))


# the lists whose entries a table keys on, so an entry may appear only once: (field, the key inside an entry)
_UNIQUE = {"role": (("skills", None), ("agents", None)), "crew": (("roles", "role"),)}


def _nul(value: Any, path: str, out: List[str]) -> None:
    """Postgres text cannot hold U+0000, nor a lone UTF-16 surrogate (U+D800..U+DFFF, which UTF-8 cannot
    encode): name every string that has one."""
    if isinstance(value, str) and "\x00" in value:
        out.append("%s: holds a NUL character" % (path or "/"))
    elif isinstance(value, str) and any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        out.append("%s: holds a lone surrogate, which is not valid Unicode text" % (path or "/"))
    elif isinstance(value, dict):
        for key, item in value.items():
            _nul(item, "%s/%s" % (path, key), out)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _nul(item, "%s/%d" % (path, index), out)


def _repeats(kind: str, record: Dict[str, Any], out: List[str]) -> None:
    """An entry a list repeats, which the link table's primary key would refuse."""
    for field, key in _UNIQUE.get(kind, ()):
        seen = set()
        for index, entry in enumerate(record.get(field) or []):
            value = entry.get(key) if key else entry
            if value in seen:
                out.append("/%s/%d%s: duplicate" % (field, index, "/" + key if key else ""))
            seen.add(value)


def validate(kind: str, record: Any) -> None:
    """Raise Invalid, naming each field path, when record is not a valid one of its kind: it must match the
    kind's JSON Schema, and also hold nothing a registry table would refuse (a NUL, a repeated link)."""
    definition = schema(kind)
    jsonschema_lite.validate(definition, record)
    problems: List[str] = []
    _nul(record, "", problems)
    _repeats(kind, record, problems)
    if problems:
        raise Invalid("%s: %s" % (definition.get("title", kind), "; ".join(problems)))


def printable(text: str) -> str:
    """The text with what this console cannot show written as an escape: a lone surrogate, or on a console that
    is not UTF-8 any character outside its set. A record's own keys are quoted in messages, so either can come."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    return text.encode(encoding, "backslashreplace").decode(encoding)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check one record file against its kind's schema")
    check.add_argument("kind", choices=KINDS)
    check.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        record = json.loads(args.file.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:  # RecursionError: nested past what Python reads
        print("cannot read %s: %s" % (args.file, type(exc).__name__), file=sys.stderr)
        return 1
    try:
        validate(args.kind, record)
    except Invalid as exc:
        print(printable("%s is not a valid %s: %s" % (args.file, args.kind, exc)))
        return 1
    print("%s is a valid %s." % (args.file, args.kind))
    return 0


if __name__ == "__main__":
    sys.exit(main())
