#!/usr/bin/env python3
"""Load the ai_agency_plugins repository's skills, agents, crew roles and crew into the registry.

    seed.py        # from any folder inside the repository

The repository's files are the data: every SKILL.md and agent file under plugins/ (_template left out),
the roles and their default members in the crew-workflow skill's members.json, each member's plugin.json,
and the repository's own .claude/crew.json when it has one. Each record is checked first. When any file is
invalid, every problem is listed with its file and field, and nothing is written. The write is one
transaction: new records are inserted, changed ones updated, the rest left alone. A record the repository
no longer has is reported, never deleted. Exit 0 when the registry matches the repository, else 1.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import registry  # noqa: E402  (puts the postgres-layer skill's scripts on the path)
import pgconfig  # noqa: E402
import pgmigrate  # noqa: E402

CREW = "default"
MEMBERS = Path("plugins") / "_shared" / "skills" / "crew-workflow" / "scripts" / "members.json"
ROSTER = Path(".claude") / "crew.json"
OFF = "off"
# a whole quoted value, then at most a comment
QUOTED = re.compile(r'''("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')\s*(?:(?<=\s)#.*)?\Z''')
NOTHING = "Nothing was written."
NO_TABLES = "Not done: the registry tables do not exist yet. Run /postgres:setup, then run this again."
# the columns of each kind's own table; the links are read and written beside them
COLUMNS = {"skill": ("name", "description", "license", "version"), "agent": ("name", "description", "model", "tools"),
           "role": ("name", "title", "description"), "crew": ("name", "description")}

Records = Dict[str, Dict[str, Dict[str, Any]]]


class SourceError(Exception):
    """The repository cannot be loaded. The message has one line per problem: the file, then the field."""


def find_repo(start: Path) -> Optional[Path]:
    """The ai_agency_plugins repository holding start, or None."""
    here = Path(start).resolve()
    for folder in (here, *here.parents):
        if (folder / "tools" / "apkit" / "__main__.py").is_file() and (folder / "plugins" / "_shared").is_dir():
            return folder
    return None


def _parts(text: str) -> List[str]:
    """A comma-separated list's items; a comma inside parentheses, as in Bash(a, b), is part of its item."""
    return [part.strip() for part in re.split(r",(?![^()]*\))", text) if part.strip()]


def _scalar(raw: str) -> Any:
    raw = raw.strip()
    if raw[:1] in ("'", '"'):
        quoted = QUOTED.match(raw)
        if not quoted:
            raise ValueError("not one whole quoted value")
        if raw[0] == "'":
            return quoted.group(1)[1:-1].replace("''", "'")
        try:
            return json.loads(quoted.group(1))  # YAML's double-quoted escapes used here are JSON's
        except ValueError:
            raise ValueError("a quoted value with an escape that is not supported here")
    if raw[:1] == "[" and raw[-1:] == "]":
        return [_scalar(part) for part in _parts(raw[1:-1])]
    if raw[:1] in ("|", ">", "&", "*", "{", "["):
        raise ValueError("a value starting with %s is not supported here" % raw[0])
    return re.split(r"\s#", raw, maxsplit=1)[0].rstrip()


def frontmatter(text: str) -> Dict[str, Any]:
    """The --- block's fields, as text: 'key: value', a list, or one level of nested 'key: value'. Anything else
    is a ValueError, never a guess; its message starts with the field's path when one field is at fault. Read here so the plugin needs neither PyYAML nor the repository's code."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("no --- frontmatter at the top")
    ends = [at for at, line in enumerate(lines[1:], 1) if line.strip() == "---"]
    if not ends:
        raise ValueError("the --- frontmatter is never closed")
    out: Dict[str, Any] = {}
    key = indent = None

    def value_of(raw: str, path: str) -> Any:
        try:
            return _scalar(raw)
        except ValueError as exc:
            raise ValueError("%s: %s" % (path, exc))

    for line in lines[1:ends[0]]:
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        if line[:1].isspace() or item.startswith("- "):
            if key is None or not (out[key] is None or isinstance(out[key], (dict, list))):
                raise ValueError("%sa line that continues a value is not supported here" % (
                    "/%s: " % key if key else ""))
            depth = len(line) - len(line.lstrip())
            indent = depth if indent is None else indent
            if depth != indent:
                raise ValueError("/%s: more than one level under it is not supported here" % key)
            if item.startswith("- ") and not isinstance(out[key], dict):
                out[key] = (out[key] or []) + [value_of(item[2:], "/%s/%d" % (key, len(out[key] or [])))]
                continue
            name, colon, value = item.partition(":")
            if not colon or isinstance(out[key], list):
                raise ValueError("/%s: a line under it is not 'key: value'" % key)
            out[key] = dict(out[key] or {}, **{name.strip(): value_of(value, "/%s/%s" % (key, name.strip()))})
            continue
        key, colon, value = line.partition(":")
        key, indent = key.strip(), None
        if not colon:
            raise ValueError("a line is not 'key: value'")
        out[key] = value_of(value, "/%s" % key) if value.strip() else None
    return out


def _has_files(folder: Path) -> bool:
    """Whether the folder holds anything but Python's caches, which outlive a switch of branches."""
    return any(path.is_file() and "__pycache__" not in path.parts for path in folder.rglob("*"))


class _Source:
    """One read of the repository: the records found, and every problem met on the way."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.problems: List[str] = []
        self.records: Records = {kind: {} for kind in registry.KINDS}
        self.files: Dict[Tuple[str, str], Path] = {}
        self.manifests: Dict[str, Dict[str, Any]] = {}
        self.skills: Dict[str, List[str]] = {}
        self.agents: Dict[str, List[str]] = {}

    def problem(self, path: Path, what: str) -> None:
        self.problems.append("%s: %s" % (path.relative_to(self.root).as_posix(), what))

    def text(self, path: Path) -> Optional[str]:
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            self.problem(path, "cannot be read (%s)" % type(exc).__name__)
            return None

    def json(self, path: Path) -> Optional[Dict[str, Any]]:
        text = self.text(path)
        if text is None:
            return None
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):  # RecursionError: nested past what Python reads
            self.problem(path, "is not valid JSON")
            return None
        if not isinstance(data, dict):
            self.problem(path, "/: expected an object")
            return None
        return data

    def valid(self, kind: str, record: Dict[str, Any], path: Path, at: str = "") -> bool:
        """Whether the record is valid; each problem is named by its field, under at when the file holds several."""
        try:
            registry.validate(kind, record)
        except registry.Invalid as exc:
            for problem in str(exc).split(": ", 1)[1].split("; "):
                self.problem(path, at + problem)
            return False
        return True

    def add(self, kind: str, record: Dict[str, Any], path: Path) -> Optional[str]:
        """Keep a valid record; its name, or None when it is refused."""
        record = {field: value for field, value in record.items() if value not in (None, [])}
        if not self.valid(kind, record, path):
            return None
        name = record["name"]
        if name in self.records[kind]:
            self.problem(path, "/name: %s is already the %s in %s" % (
                name, kind, self.files[kind, name].relative_to(self.root).as_posix()))
            return None
        self.records[kind][name] = record
        self.files[kind, name] = path
        return name

    def meta(self, path: Path) -> Optional[Dict[str, Any]]:
        text = self.text(path)
        if text is None:
            return None
        try:
            return frontmatter(text)
        except ValueError as exc:
            self.problem(path, str(exc) if str(exc).startswith("/") else "frontmatter: %s" % exc)
            return None

    def plugin(self, folder: Path) -> None:
        name = folder.name
        if name != "_shared":
            manifest = self.json(folder / "plugin.json")
            if manifest is not None:
                self.manifests[name] = manifest
        self.skills[name], self.agents[name] = [], []
        for skill in sorted(p for p in folder.glob("skills/*") if p.is_dir() and _has_files(p)):
            path = skill / "SKILL.md"
            meta = self.meta(path)
            if meta is not None:
                about = meta.get("metadata")
                if about is not None and not isinstance(about, dict):
                    self.problem(path, "/metadata: expected an object")
                version = about.get("version") if isinstance(about, dict) else None
                added = self.add("skill", {"name": meta.get("name"), "description": meta.get("description"),
                                           "license": meta.get("license"), "version": version}, path)
                self.skills[name] += [added] if added else []
        for path in sorted(folder.glob("agents/*.md")):
            meta = self.meta(path)
            if meta is not None:
                tools = meta.get("tools")
                if isinstance(tools, str):
                    tools = _parts(tools)
                added = self.add("agent", {"name": meta.get("name"), "description": meta.get("description"),
                                           "model": meta.get("model"), "tools": tools}, path)
                self.agents[name] += [added] if added else []

    def shared(self) -> None:
        """Each plugin's shared_skills join its own skills."""
        for name, manifest in self.manifests.items():
            path = self.root / "plugins" / name / "plugin.json"
            shared = manifest.get("shared_skills", [])
            if not isinstance(shared, list):
                self.problem(path, "/shared_skills: expected an array")
                continue
            for at, skill in enumerate(shared):
                if not isinstance(skill, str) or skill not in self.skills.get("_shared", []):
                    self.problem(path, "/shared_skills/%d: no shared skill %s" % (at, json.dumps(skill)))
                elif skill not in self.skills[name]:
                    self.skills[name].append(skill)

    def roles(self) -> Dict[str, str]:
        """{role: its default member}, each title checked."""
        path = self.root / MEMBERS
        data = self.json(path)
        if data is None:
            return {}
        roles = data.get("roles")
        if not isinstance(roles, dict) or not roles:
            self.problem(path, "/roles: expected an object naming each role")
            return {}
        out = {}
        for role, info in roles.items():
            if not isinstance(info, dict):
                self.problem(path, "/roles/%s: expected an object" % role)
            elif not isinstance(info.get("default"), str) or info["default"] not in self.manifests:
                self.problem(path, "/roles/%s/default: no such plugin" % role)
            elif self.valid("role", {k: v for k, v in (("name", role), ("title", info.get("title"))) if v is not None},
                            path, "/roles/%s" % role):
                out[role] = info["default"]
        self.titles = {role: roles[role]["title"] for role in out}
        return out

    def roster(self, defaults: Dict[str, str]) -> Dict[str, str]:
        """{role: the plugin filling it, or "off"}: the defaults, as the repository's crew.json changes them."""
        chosen = dict(defaults)
        path = self.root / ROSTER
        data = self.json(path) if path.is_file() else {"roles": {}}
        if data is None:
            return chosen
        roles = data.get("roles")
        if not isinstance(roles, dict):
            self.problem(path, "/roles: expected an object")
            return chosen
        for role, member in roles.items():
            if role not in defaults:
                self.problem(path, "/roles/%s: no such role" % role)
                continue
            declared = self.manifests.get(member, {}).get("crew") if isinstance(member, str) else None
            fills = isinstance(declared, dict) and declared.get("role") == role
            if member in (OFF, defaults[role]) or fills:
                chosen[role] = member
            else:
                self.problem(path, "/roles/%s: not a plugin that fills this role, nor \"off\"" % role)
        return chosen

    def read(self) -> Records:
        for folder in sorted((self.root / "plugins").iterdir()):
            if folder.is_dir() and folder.name != "_template" and _has_files(folder):
                self.plugin(folder)
        self.shared()
        defaults = self.roles()
        chosen = self.roster(defaults)
        for role, default in defaults.items():
            member = default if chosen[role] == OFF else chosen[role]
            self.add("role", {"name": role, "title": self.titles[role],
                              "description": self.manifests[member].get("description"),
                              "skills": sorted(self.skills[member]), "agents": sorted(self.agents[member])},
                     self.root / "plugins" / member / "plugin.json")
        crew = {"name": CREW, "description": "The crew of the ai_agency_plugins repository.",
                "roles": [{"role": role, "member": chosen[role]} for role in sorted(chosen) if chosen[role] != OFF]}
        if self.valid("crew", crew, self.root / MEMBERS):
            self.records["crew"][CREW] = crew
        if self.problems:
            raise SourceError("\n".join(self.problems))
        return self.records


def collect(root: Path) -> Records:
    """{kind: {name: record}} for the whole repository, every record valid; SourceError naming every problem."""
    return _Source(Path(root)).read()


def stored(connection: Any) -> Records:
    """The registry's records, in the shape collect() gives."""
    out: Records = {}
    for kind, columns in COLUMNS.items():
        out[kind] = {}
        for row in connection.execute("SELECT %s FROM registry.%s" % (", ".join(columns), kind)).fetchall():
            out[kind][row[0]] = {field: value for field, value in zip(columns, row) if value not in (None, [])}
    for table, field in (("role_skill", "skill"), ("role_agent", "agent")):
        for role, name in connection.execute("SELECT role, %s FROM registry.%s" % (field, table)).fetchall():
            out["role"][role].setdefault(field + "s", []).append(name)
    for record in out["role"].values():
        for field in ("skills", "agents"):
            if field in record:
                record[field].sort()  # here, as collect() sorts: the server's collation may order differently
    for record in out["crew"].values():
        record["roles"] = []
    for crew, role, member in connection.execute("SELECT crew, role, member FROM registry.crew_role").fetchall():
        out["crew"][crew]["roles"].append({"role": role, "member": member})
    for record in out["crew"].values():
        record["roles"].sort(key=lambda entry: entry["role"])
    return out


def _links(kind: str, record: Dict[str, Any]) -> Iterator[Tuple[str, str, List[Tuple[str, ...]]]]:
    """(table, its columns, its rows) for the links a record holds."""
    name = record["name"]
    if kind == "role":
        yield "role_skill", "role, skill", [(name, skill) for skill in record.get("skills", [])]
        yield "role_agent", "role, agent", [(name, agent) for agent in record.get("agents", [])]
    elif kind == "crew":
        yield "crew_role", "crew, role, member", [(name, entry["role"], entry["member"]) for entry in record["roles"]]


def _write(connection: Any, kind: str, record: Dict[str, Any]) -> None:
    """Insert or replace one record, and its links."""
    columns = COLUMNS[kind]
    values = [record.get(field, [] if field == "tools" else None) for field in columns]
    connection.execute(
        "INSERT INTO registry.%s (%s) VALUES (%s) ON CONFLICT (name) DO UPDATE SET %s, updated_at = now()" % (
            kind, ", ".join(columns), ", ".join(["%s"] * len(columns)),
            ", ".join("%s = EXCLUDED.%s" % (field, field) for field in columns[1:])), values)
    for table, names, rows in _links(kind, record):
        connection.execute("DELETE FROM registry.%s WHERE %s = %%s" % (table, kind), (record["name"],))
        for row in rows:
            connection.execute("INSERT INTO registry.%s (%s) VALUES (%s)" % (
                table, names, ", ".join(["%s"] * len(row))), row)


def load(connection: Any, records: Records) -> Tuple[Dict[str, Dict[str, int]], List[str]]:
    """Bring the registry up to the records in one transaction: the counts per kind, and what only it holds."""
    counts = {}
    with connection.transaction():
        # the migrations' own lock: two seeds, or a seed and a setup, never run at once
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (pgmigrate._lock(registry.SCHEMA),))
        before = stored(connection)
        for kind in registry.KINDS:  # in this order each link's records exist before it
            count = counts[kind] = {"inserted": 0, "updated": 0, "unchanged": 0}
            for name, record in sorted(records[kind].items()):
                old = before[kind].get(name)
                count["inserted" if old is None else "unchanged" if old == record else "updated"] += 1
                if old != record:
                    _write(connection, kind, record)
    extra = ["%s %s" % (kind, name) for kind in registry.KINDS for name in sorted(set(before[kind]) - set(records[kind]))]
    return counts, extra


def run(start: Path, env: Mapping[str, str] = os.environ, log=print) -> int:
    root = find_repo(start)
    if root is None:
        log("Not done: this folder is not inside the ai_agency_plugins repository, which the registry is loaded "
            "from. Run this again from that repository. " + NOTHING)
        return 1
    try:
        records = collect(root)
    except SourceError as exc:
        log("Not done: these files are invalid. %s\n%s" % (NOTHING, exc))
        return 1
    try:
        found = pgconfig.uri(env)
        uri = pgconfig.connection(found, env) if found else None
    except pgconfig.ConfigError as exc:
        log("Not done: %s" % exc)
        return 1
    if uri is None:
        log("Not done: no database is connected yet. Run /postgres:setup, then run this again.")
        return 1
    pgconfig.add_driver_path(env)
    try:
        import psycopg
    except ImportError:
        log("Not done: the Postgres driver is not installed. Run /postgres:setup, then run this again.")
        return 1
    try:
        with psycopg.connect(uri, connect_timeout=10, autocommit=True, client_encoding="utf8") as connection:
            counts, extra = load(connection, records)
    except (psycopg.errors.UndefinedTable, psycopg.errors.InvalidSchemaName):
        log(NO_TABLES)
        return 1
    except psycopg.Error as exc:
        first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        log("Not done: %s. %s" % (pgconfig.redact(first, uri).rstrip("."), NOTHING))
        return 1
    total = {what: sum(count[what] for count in counts.values()) for what in ("inserted", "updated", "unchanged")}
    line = "%(inserted)d inserted, %(updated)d updated, %(unchanged)d unchanged"
    log("Registry: " + line % total + ".")
    for kind in registry.KINDS:
        log("  %s: %s" % (kind, line % counts[kind]))
    if extra:
        log("In the registry but not in this repository (kept): %s." % ", ".join(extra))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n\n")[0]).parse_args(argv)
    return run(Path.cwd(), log=lambda text: print(registry.printable(text)))


if __name__ == "__main__":
    sys.exit(main())
