#!/usr/bin/env python3
"""The registry's records: skills, agents, roles, members and crews, each described by its JSON Schema.

    registry.py list <skill|agent|role|member|crew>            every record of a type, as JSON
    registry.py get <skill|agent|role|member|crew> <name>      one record; a crew with its roles, members, skills and agents
    registry.py check <skill|agent|role|member|crew> <file>    check a record file against its schema
    registry.py releases [<plugin>]                            every published release, newest first
    registry.py files <plugin> [--release ID]                  a release's files (the plugin's newest by default)
    registry.py file <plugin> <path> [--release ID]            one file of a release, as text
    registry.py search <phrase> [--plugin P]                   the files of the newest releases that contain it
    registry.py skill-files <skill> [--plugin P]               a skill's files, with every plugin that ships it
    registry.py skill-file <skill> [<path>] [--plugin P]       one file of a skill as text (SKILL.md by default)

list, get and the release reads read the database and change nothing (store.py has the contract): exit 0 with JSON on
stdout, or exit 1 with the reason on stderr. check exits 0 when the record is valid, and 1 with each
problem's field path (e.g. "/roles/0/member: required") when it is not. The schemas are plain draft 2020-12 files in ../schemas, so any JSON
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
KINDS = ("skill", "agent", "role", "member", "crew")  # each one links only to those before it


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


# the lists whose entries a table keys on, so an entry may appear only once
_UNIQUE = {"role": ("skills", "agents"), "member": ("skills", "agents"), "crew": ("roles",)}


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
    for field in _UNIQUE.get(kind, ()):
        seen = set()
        for index, entry in enumerate(record.get(field) or []):
            value = tuple(sorted(entry.items())) if isinstance(entry, dict) else entry
            if value in seen:
                out.append("/%s/%d: duplicate" % (field, index))
            seen.add(value)


def problems(kind: str, record: Any) -> List[str]:
    """Each way record is not a valid one of its kind, as "<field path>: <problem>"; [] when it is. It must match
    the kind's JSON Schema, and also hold nothing a registry table would refuse (a NUL, a repeated link)."""
    out = jsonschema_lite.errors(schema(kind), record)
    if not out:
        _nul(record, "", out)
        _repeats(kind, record, out)
    return out


def validate(kind: str, record: Any) -> None:
    """Raise Invalid, naming each field path, when record is not a valid one of its kind."""
    found = problems(kind, record)
    if found:
        raise Invalid("%s: %s" % (schema(kind).get("title", kind), "; ".join(found)))


def printable(text: str) -> str:
    """The text with what this console cannot show written as an escape: a lone surrogate, or on a console that
    is not UTF-8 any character outside its set. A record's own keys are quoted in messages, so either can come."""
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    return text.encode(encoding, "backslashreplace").decode(encoding)


def _read(args: argparse.Namespace) -> int:
    import releases  # here, not above: they import this module
    import store
    readers = {"list": lambda: store.list_records(args.kind), "get": lambda: store.get_record(args.kind, args.name),
               "releases": lambda: releases.list_releases(args.plugin),
               "files": lambda: releases.release_files(args.plugin, args.release),
               "file": lambda: releases.file_text(args.plugin, args.path, args.release),
               "search": lambda: releases.search(args.phrase, args.plugin),
               "skill-files": lambda: releases.skill_files(args.skill, args.plugin),
               "skill-file": lambda: releases.skill_file(args.skill, args.path, args.plugin)}
    try:
        found = readers[args.command]()
    except store.Refused as exc:
        print(exc, file=sys.stderr)
        return 1
    except store.Unavailable as exc:
        print("the registry cannot be read: %s" % exc, file=sys.stderr)
        return 1
    print(json.dumps(found, indent=2))  # ASCII only, so every console can print it
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check one record file against its kind's schema")
    check.add_argument("kind", choices=KINDS)
    check.add_argument("file", type=Path)
    for name, about in (("list", "print every record of a type"), ("get", "print one record")):
        reader = sub.add_parser(name, help=about)
        reader.add_argument("kind", metavar="type", nargs="?", help="one of %s" % ", ".join(KINDS))
        if name == "get":
            reader.add_argument("name", nargs="?", help="the record's exact name")
    sub.add_parser("releases", help="print every published release").add_argument("plugin", nargs="?")
    for name, about in (("files", "print a release's files"), ("file", "print one file of a release")):
        reader = sub.add_parser(name, help=about)
        reader.add_argument("plugin")
        if name == "file":
            reader.add_argument("path", help="its path in the release, e.g. skills/<skill>/SKILL.md")
        reader.add_argument("--release", type=int, help="a release id from `releases` (default: the newest)")
    finder = sub.add_parser("search", help="find the files of the newest releases that contain a phrase")
    finder.add_argument("phrase")
    finder.add_argument("--plugin", help="only this plugin's files")
    for name, about in (("skill-files", "print a skill's files, with every plugin that ships it"),
                        ("skill-file", "print one file of a skill as text")):
        reader = sub.add_parser(name, help=about)
        reader.add_argument("skill", help="the skill's exact name, e.g. pr-review")
        if name == "skill-file":
            reader.add_argument("path", nargs="?", help="its path in the skill's folder (default: SKILL.md)")
        reader.add_argument("--plugin", help="the copy this plugin ships (needed when the copies differ)")
    args = parser.parse_args(argv)
    if args.command != "check":
        return _read(args)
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
