#!/usr/bin/env python3
"""Carry one crew, member, role, skill or agent from a registry to another, as a JSON file.

    transfer.py export <skill|agent|role|member|crew> <name> [file]       default file: <type>-<name>.json
    transfer.py import <file> [--skip <type>/<name> ...]           list what it would do; writes nothing
    transfer.py import <file> [--skip ...] --approved <code>       do what that listing said

A file holds the named record and every record it links to, so it is complete on its own (../schemas/export.json).
A version 1 file has no members: each one it names gets a record with its role's skills and agents, unless the
registry already holds that member.
An export never replaces a file, and is refused when a record holds what looks like a secret. An import checks
the whole file first, then lists each record it would insert, update or skip, with the text, and a code. The code stands for that file,
those skips and the records as they are in the registry: when any of them changes, a new listing is needed. The
write is one transaction, and a record the file does not hold is left alone. Exit 0 when done, else 1 with the
reason; no message quotes a secret.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import registry  # noqa: E402  (puts the postgres-layer skill's scripts on the path)
import jsonschema_lite  # noqa: E402
import pgconfig  # noqa: E402
import store  # noqa: E402
from store import Records, Refused  # noqa: E402

FORMAT_VERSION = 2
WITHOUT_MEMBERS = 1  # the version before members had records of their own
NOTHING = "Nothing was written."
SHOWN = 20  # problems listed before the rest are only counted
MAX_BYTES = 8_000_000  # a larger file is not read
MAX_RECORDS = 1000  # more than anyone can approve in one listing
WIDTH = 200  # characters of one problem shown; a text to approve is shown whole
# $PGPASSWORD or ${DB_PASSWORD}: names a variable, so it is not the secret itself
VARIABLE = r"""["']?\$(?-i:[A-Z_][A-Z0-9_]*|\{[A-Z_][A-Z0-9_]*\})(?=["'&.,:;!?)`}\]]*(?:\s|\Z))"""
SECRETS = (
    ("a connection string", r"(?i)\bpostgres(?:ql)?://[\w\[%]"),
    # any scheme's user:password@, where a port and a path or query (http://localhost:80/@x) is no password
    ("a password in a URL", r"(?i)\b[a-z][a-z0-9+.-]*://[^\s/:@]*:(?!\d+(?:/|\?[^\s@=]*=))[^\s@]+@"),
    ("a password", r"(?i)(?:password|passwd|pwd)\s*=\s*(?!" + VARIABLE + r")[^\s&]"),
    # PGPASSWORD, "password": "...", API_KEY, aws_secret_access_key: a value with a digit, so prose is not one
    ("a password or key", r"""(?i)(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)["']?\s*[:=]\s*(?!"""
                          + VARIABLE + r""")["']?(?=[^\s"'&]*\d)[^\s"'&]{8,}"""),
    ("a private key", r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"),
    ("a token", r"\b(?:npg_\w{8,}|napi_\w{20,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|npm_\w{20,}|"
                r"hf_\w{20,}|sk-[\w-]{20,}|[sr]k_(?:live|test)_\w{10,}|A[KS]IA[0-9A-Z]{16}|xox[abeoprs]-[\w-]{10,}|"
                r"xapp-[\w-]{10,}|AIza[\w-]{30,}|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.)|"
                r"(?i:\bbearer\s+(?=\S*\d)[\w.~+/=-]{16,}|hooks\.slack\.com/services/\w)"),
)


class Step(NamedTuple):
    """What an import does with one record."""
    action: str  # insert, update, skip or unchanged
    kind: str
    name: str
    fields: List[str]  # those an update changes


def _plain(text: str) -> str:
    """The text with every character that is not printable written as an escape: a file's own keys are quoted in
    messages, and must not add lines or colors to them."""
    return "".join(char if char.isprintable() else "\\u%04x" % ord(char) for char in text)


def _short(text: str) -> str:
    """The text as one plain line, cut where it is long, saying so."""
    cut = len(text) - WIDTH
    return _plain(text[:WIDTH]) + (" ... (%d more characters: read the file)" % cut if cut > 0 else "")


def _refuse(intro: str, problems: Sequence[str]) -> None:
    """Refused with one line per problem, when there are any."""
    if problems:
        more = ["... and %d more" % (len(problems) - SHOWN)] if len(problems) > SHOWN else []
        raise Refused("\n  ".join([intro] + [_short(problem) for problem in problems[:SHOWN]] + more))


def _links(kind: str, record: Dict[str, Any]) -> Iterator[Tuple[str, str, str]]:
    """(its place in the record, the kind, the name) of each record this one links to."""
    if kind == "member":
        yield "/role", "role", record["role"]
    if kind in store.LINKED:
        for linked in ("skill", "agent"):
            for at, entry in enumerate(record.get(linked + "s", [])):
                yield "/%ss/%d" % (linked, at), linked, entry
    if kind == "crew":
        for at, entry in enumerate(record["roles"]):
            for linked in ("role", "member"):
                yield "/roles/%d/%s" % (at, linked), linked, entry[linked]


def _problems(data: Any) -> List[str]:
    """Each way data is not an export file, as "<its place>: <problem>"."""
    if not isinstance(data, dict):
        return ["/: expected an object"]
    if "format_version" not in data:
        return ["/format_version: required"]
    if type(data["format_version"]) is not int or data["format_version"] not in (WITHOUT_MEMBERS, FORMAT_VERSION):
        return ["/format_version: not known; this plugin reads versions %d and %d" % (WITHOUT_MEMBERS, FORMAT_VERSION)]
    older = data["format_version"] == WITHOUT_MEMBERS
    if older:
        if "members" in data or data.get("type") == "member":
            return ["/format_version: version %d has no members" % WITHOUT_MEMBERS]
        data = dict(data, format_version=FORMAT_VERSION, members=[])
    out = jsonschema_lite.errors(jsonschema_lite.load(registry.SCHEMAS / "export.json"), data)
    if out:
        return out
    if sum(len(data[kind + "s"]) for kind in registry.KINDS) > MAX_RECORDS:
        return ["/: more than %d records" % MAX_RECORDS]
    names: Dict[str, Set[str]] = {kind: set() for kind in registry.KINDS}
    for kind in registry.KINDS:
        for at, record in enumerate(data[kind + "s"]):
            found = registry.problems(kind, record)
            if not found and record["name"] in names[kind]:
                found = ["/name: duplicate"]
            out += ["/%ss/%d%s" % (kind, at, problem) for problem in found]
            if not found:
                names[kind].add(record["name"])
    if out:
        return out  # before the links: a record that is itself invalid would be reported missing as well
    for kind in registry.KINDS:
        for at, record in enumerate(data[kind + "s"]):
            out += ["/%ss/%d%s: no %s %s in this file" % (kind, at, place, linked, name)
                    for place, linked, name in _links(kind, record) if name not in names[linked] and not (older and linked == "member")]
    if data["name"] not in names[data["type"]]:
        out.append("/name: no %s %s in this file" % (data["type"], data["name"]))
    return out


def _as_stored(kind: str, record: Dict[str, Any]) -> Dict[str, Any]:
    """The record as the registry gives it back: no empty list but a crew's roles, and its links in name order."""
    out = {field: value for field, value in record.items() if value != [] or (kind, field) == ("crew", "roles")}
    if kind == "crew":
        out["roles"] = sorted(out["roles"], key=lambda entry: (entry["role"], entry["member"]))
    for field in ("skills", "agents"):
        if field in out:
            out[field] = sorted(out[field])
    return out


def read(path: Path) -> Tuple[str, str, Records]:
    """(type, name, records) of an export file, every record valid; Refused naming every problem."""
    try:
        with open(str(path), "rb") as file:
            raw = file.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise Refused("%s is too large to be an export: over %d MB" % (_plain(str(path)), MAX_BYTES // 1_000_000))
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:  # RecursionError: nested past what Python reads
        raise Refused("cannot read %s: %s" % (_plain(str(path)), type(exc).__name__))
    _refuse("%s is not a valid export." % _plain(str(path)), _problems(data))
    return data["type"], data["name"], {
        kind: {record["name"]: _as_stored(kind, record) for record in data.get(kind + "s", [])} for kind in registry.KINDS}


def with_members(records: Records, before: Records, skipped: Sequence[str] = ()) -> Records:
    """The records with one for each member a crew names that neither they nor the registry hold, as in a version 1
    file: what is known of it is its role's description, skills and agents. A skipped crew gets none."""
    members = dict(records["member"])
    for name, crew in records["crew"].items():
        if "crew/" + name in skipped:
            continue
        # the role named like the member first, as the migration chooses it
        for entry in sorted(crew["roles"], key=lambda entry: entry["role"] != entry["member"]):
            member, role = entry["member"], records["role"][entry["role"]]
            if member not in members and member not in before["member"]:
                members[member] = dict({"name": member, "role": role["name"], "specialty": "general"}, **{
                    field: role[field] for field in ("description", "skills", "agents") if field in role})
    return dict(records, member=members)


def _texts(value: Any, path: str = "") -> Iterator[Tuple[str, str]]:
    """(its place, the text) of every string in a record."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, (dict, list)):
        for key, item in value.items() if isinstance(value, dict) else enumerate(value):
            yield from _texts(item, "%s/%s" % (path, key))


def secrets_in(records: Records, uri: Optional[str]) -> List[str]:
    """Where a record's text holds what looks like a secret, or the password of uri, the registry's own database.
    The secret is never quoted. A password under 8 characters, or under 16 that are all lowercase letters, may
    be an ordinary word ("postgres") found everywhere, so it is not looked for."""
    own = [word for word in pgconfig.passwords(uri or "")
           if len(word) >= (16 if word.isalpha() and word.islower() else 8)]
    out = []
    for kind, named in records.items():
        for name, record in named.items():
            for place, text in _texts(record):
                what = next((what for what, pattern in SECRETS if re.search(pattern, text)), None)
                if what is None and any(word in text for word in own):
                    what = "this database's password"
                if what:
                    out.append("%s %s: %s: looks like it holds %s" % (kind, name, place, what))
    return out


def export(kind: Optional[str], name: Optional[str], path: Optional[Path], env: Mapping[str, str] = os.environ) -> str:
    """Write one record and all it links to, to a new file; what was done, in one line."""
    kind, name = store.wanted(kind, name)
    with store.reading(env) as connection:
        found = store.with_links(store.stored(connection), kind, name)
    data = dict({"format_version": FORMAT_VERSION, "type": kind, "name": name},
                **{each + "s": found[each] for each in registry.KINDS})
    _refuse("the registry holds a record that cannot be exported.", _problems(data))
    _refuse("a record holds what looks like a secret. Remove it from the registry, then export again.", secrets_in(
        {each: {record["name"]: record for record in found[each]} for each in registry.KINDS}, pgconfig.uri(env)))
    path = path or Path("%s-%s.json" % (kind, name))
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    created = False
    try:
        with open(str(path), "x", encoding="utf-8", newline="\n") as out:  # x: never over a file that is there
            created = True
            out.write(text)
    except FileExistsError:
        raise Refused("%s already exists, and an export never replaces a file: name another one" % _plain(str(path)))
    except OSError as exc:
        if created:  # closed by now, as Windows needs before it deletes a file
            with contextlib.suppress(OSError):
                os.unlink(str(path))
        raise Refused("cannot write %s: %s" % (_plain(str(path)), type(exc).__name__))
    return "Exported %s %s to %s: %s." % (
        kind, name, _plain(str(path)), ", ".join("%d %s" % (len(found[each]), each) for each in registry.KINDS))


def plan(before: Records, records: Records, skip: Set[Tuple[str, str]]) -> List[Step]:
    """What an import does with each record, in the order it writes them. Refused when a record that is written
    would link to one that is neither in the registry nor written."""
    steps = []
    for kind in registry.KINDS:  # in this order each link's records exist before it
        for name, record in sorted(records[kind].items()):
            old = before[kind].get(name)
            fields = [] if old is None else sorted(
                field for field in {*old, *record} if old.get(field) != record.get(field))
            action = "skip" if (kind, name) in skip else "insert" if old is None else "update" if fields else "unchanged"
            steps.append(Step(action, kind, name, fields))
    missing = {(step.kind, step.name) for step in steps if step.action == "skip"} - {
        (kind, name) for kind in before for name in before[kind]}
    _refuse("a skipped record is needed. Skip what needs it too, or import it.", [
        "%s %s needs %s %s" % (step.kind, step.name, linked, name)
        for step in steps if step.action in ("insert", "update")
        for _, linked, name in _links(step.kind, records[step.kind][step.name]) if (linked, name) in missing])
    return steps


def _code(before: Records, records: Records, steps: Sequence[Step]) -> str:
    """Stands for what was listed: the file's records, the registry's own ones they would replace, and the steps."""
    old = [before[step.kind].get(step.name) for step in steps]
    return hashlib.sha256(json.dumps([old, records, steps], sort_keys=True).encode()).hexdigest()[:32]


def _shown(value: Any) -> str:
    """A field's whole value as one line: what is cut could not be approved."""
    if value is None:
        return "(none)"
    if isinstance(value, list):
        value = ", ".join("%s=%s" % (one["role"], one["member"]) if isinstance(one, dict) else one for one in value)
    return _plain(value)


def _listed(step: Step, old: Optional[Dict[str, Any]], new: Dict[str, Any]) -> List[str]:
    """A step's lines: what it does, then the text it would write, which agents later read."""
    fields = step.fields if step.action == "update" else [field for field in new if field != "name"]
    lines = ["  %-7s %s %s%s" % (step.action, step.kind, step.name,
                                 " (%s)" % ", ".join(fields) if step.action == "update" else "")]
    if step.action == "insert":
        lines += ["      %s: %s" % (field, _shown(new[field])) for field in fields]
    elif step.action == "update":
        lines += ["      %s: %s -> %s" % (field, _shown((old or {}).get(field)), _shown(new.get(field)))
                  for field in fields]
    return lines


def _skips(given: Sequence[str], records: Records) -> Set[Tuple[str, str]]:
    out = set()
    for each in given:
        kind, _, name = each.partition("/")
        if name not in records.get(kind, {}):
            raise Refused("cannot skip %s: name a record in the file as <type>/<name>, e.g. skill/pdf-tools" % _plain(each))
        out.add((kind, name))
    return out


def import_(path: Path, skip: Sequence[str] = (), approved: Optional[str] = None,
            env: Mapping[str, str] = os.environ) -> str:
    """List what importing the file would do, or with the listing's code do it; the report either way."""
    kind, name, given = read(path)
    if approved is None:
        with store.reading(env) as connection:
            before = store.stored(connection)
        skipped = _skips(skip, with_members(given, before))  # a member made for a skipped crew may be named
        records = with_members(given, before, skip)
        steps = plan(before, records, skipped)
    else:
        with store.session(env) as connection, connection.transaction():
            store.lock(connection)
            before = store.stored(connection)
            skipped = _skips(skip, with_members(given, before))
            records = with_members(given, before, skip)
            steps = plan(before, records, skipped)
            if approved != _code(before, records, steps):
                raise Refused("that code is not for this import: the file, the registry or what is skipped is not what "
                              "the preview listed. Preview it again, without --approved")
            for step in steps:
                if step.action in ("insert", "update"):
                    store.write(connection, step.kind, records[step.kind][step.name])
    title = "%s %s from %s" % (kind, name, _plain(str(path)))
    count = {action: sum(step.action == action for step in steps) for action in ("insert", "update", "skip", "unchanged")}
    if approved is not None:
        return "Imported %s: " % title + (
            "%(insert)d inserted, %(update)d updated, %(skip)d skipped, %(unchanged)d unchanged." % count)
    lines = ["Preview of " + title]
    for step in steps:
        if step.action != "unchanged":
            lines += _listed(step, before[step.kind].get(step.name), records[step.kind][step.name])
    lines.append("%(insert)d to insert, %(update)d to update, %(skip)d skipped, %(unchanged)d unchanged. " % count + NOTHING)
    if count["insert"] or count["update"]:
        lines.append("To import exactly this, run the same command with --approved %s" % _code(before, records, steps))
    else:
        lines.append("There is nothing to import.")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    out = sub.add_parser("export", help="write one record and all it links to, to a new file")
    out.add_argument("kind", metavar="type", nargs="?", help="one of %s" % ", ".join(registry.KINDS))
    out.add_argument("name", nargs="?", help="the record's exact name")
    out.add_argument("file", nargs="?", type=Path, help="the new file (default: <type>-<name>.json)")
    into = sub.add_parser("import", help="list what a file would change, then change it once approved")
    into.add_argument("file", type=Path)
    into.add_argument("--skip", action="append", default=[], metavar="TYPE/NAME", help="leave this record as it is")
    into.add_argument("--approved", metavar="CODE", help="the code the preview printed")
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            done = export(args.kind, args.name, args.file)
        else:
            done = import_(args.file, args.skip, args.approved)
    except (Refused, store.Unavailable) as exc:
        intro, _, rest = str(exc).partition("\n")
        print(registry.printable("Not done: %s. %s%s" % (intro.rstrip("."), NOTHING, "\n" + rest if rest else "")))
        return 1
    print(registry.printable(done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
