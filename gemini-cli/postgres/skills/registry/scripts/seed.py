#!/usr/bin/env python3
"""Load the ai_agency_plugins repository's skills, agents, crew roles, members and crews into the registry.

    seed.py        # from any folder inside the repository

The repository's files are the data: every SKILL.md and agent file under plugins/ (_template left out),
the roles and their default members in the crew-workflow skill's members.json, the crews in its crews.json,
each member's plugin.json, and the repository's own .claude/crew.json when it has one, which changes the crew
it names. Each record is checked first. When any file is
invalid, every problem is listed with its file and field, and nothing is written. The write is one
transaction: new records are inserted, changed ones updated, the rest left alone. A record the repository
no longer has is reported, never deleted.

Then it publishes each plugin's built files as a release (releases.py): a fresh Claude Code build of every
plugin from the commit's own files, stored whole, for an install to read back. Only a plugin whose files differ from its newest release
gets a new one. Releases come only from the default branch with nothing uncommitted under plugins/, targets/
or tools/, neither ahead of nor behind origin; from any other checkout the records are still loaded and the seed says
why no release was published. Records and releases are one transaction. Exit 0 when the registry matches
the repository, else 1.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import registry  # noqa: E402  (puts the postgres-layer skill's scripts on the path)
import releases  # noqa: E402
import store  # noqa: E402
from store import Records, stored  # noqa: E402

CREW = "default"
GENERAL = "general"  # the specialty of a member that declares none
MEMBERS = Path("plugins") / "_shared" / "skills" / "crew-workflow" / "scripts" / "members.json"
CREWS = MEMBERS.with_name("crews.json")
ROSTER = Path(".claude") / "crew.json"
OFF = "off"
# a whole quoted value, then at most a comment
QUOTED = re.compile(r'''("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')\s*(?:(?<=\s)#.*)?\Z''')
NOTHING = "Nothing was written."


class SourceError(Exception):
    """The repository cannot be loaded. The message has one line per problem: the file, then the field."""


def find_repo(start: Path) -> Optional[Path]:
    """The ai_agency_plugins repository holding start, or None."""
    here = Path(start).resolve()
    for folder in (here, *here.parents):
        if (folder / "tools" / "apkit" / "__main__.py").is_file() and (folder / "plugins" / "_shared").is_dir():
            return folder
    return None


def _parts(text: str, inline: bool = False, tools: bool = True) -> List[str]:
    """A comma-separated list's items. A comma in a quoted item is part of it, and in a list of tools so is one
    in parentheses or in quotes anywhere, as in Bash(a, b).
    An inline text is what follows a list's "[": its "]" ends the list, and only a comment may come after it.
    ValueError when a quote, a parenthesis or the list is left open: the items cannot be told apart."""
    parts, depth, quote, escaped = [""], 0, "", False
    for at, char in enumerate(text):
        if quote:
            if escaped or char == "\\" and quote == '"':
                escaped = not escaped
            elif char == quote:
                quote = ""
        elif char in "\"'" and (not text[at - 1:at].isalnum() if tools else not parts[-1].strip()):
            quote = char  # not the apostrophe in don't
        elif tools and char in "()":
            depth += 1 if char == "(" else -1
            if depth < 0:
                break
        elif char == "," and not depth:
            parts.append("")
            continue
        elif inline and char == "[" and not parts[-1].strip():
            raise ValueError("a list inside a list is not supported here")
        elif inline and char == "]" and not depth:
            if not re.match(r"\s*\Z|\s+#", text[at + 1:]):
                raise ValueError("text after a list's closing bracket")
            inline = False
            break
        parts[-1] += char
    if depth or quote:
        raise ValueError("a quote or a parenthesis without its pair")
    if inline:
        raise ValueError("a list that is never closed")
    return [part.strip() for part in parts if part.strip()]


def _scalar(raw: str, tools: bool = False) -> Any:
    """The value as text or a list of texts; None when there is none, or only a comment."""
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return None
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
    if raw[:1] == "[":
        return [_scalar(part) for part in _parts(raw[1:], inline=True, tools=tools)]
    if raw[:1] in ("|", ">", "&", "*", "{"):
        raise ValueError("a value starting with %s is not supported here" % raw[0])
    return re.split(r"\s#", raw, maxsplit=1)[0].rstrip()


def frontmatter(text: str) -> Dict[str, Any]:
    """The --- block's fields, as text: 'key: value', a list, or one level of nested 'key: value'. Anything else
    is a ValueError, never a guess; its message starts with the field's path when one field is at fault. Read
    here so the plugin needs neither PyYAML nor the repository's code."""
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
            return _scalar(raw, tools=path == "/tools")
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
                path = "/%s/%d" % (key, len(out[key] or []))
                if item[2:].lstrip().startswith(("- ", "[")):
                    raise ValueError("%s: a list inside a list is not supported here" % path)
                out[key] = (out[key] or []) + [value_of(item[2:], path)]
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
        out[key] = value_of(value, "/%s" % key)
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
                    try:
                        tools = _parts(tools)
                    except ValueError as exc:
                        self.problem(path, "/tools: %s" % exc)
                        continue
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

    def member(self, role: str, member: str, path: Path, at: str) -> bool:
        """Whether the registry can hold this member; a name it cannot is named at its own place in the file."""
        try:
            registry.validate("crew", {"name": CREW, "roles": [{"role": role, "member": member}]})
        except registry.Invalid as exc:
            self.problem(path, "%s: %s" % (at, str(exc).split(": ", 2)[2]))
            return False
        return True

    def declared(self, plugin: Any) -> Dict[str, Any]:
        """What the plugin's manifest says of its place on a crew."""
        found = self.manifests.get(plugin, {}).get("crew") if isinstance(plugin, str) else None
        return found if isinstance(found, dict) else {}

    def roles(self) -> Dict[str, List[str]]:
        """{role: [its one default member]}, each title checked: a role takes one member."""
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
            at = "/roles/%s" % role
            if not isinstance(info, dict):
                self.problem(path, at + ": expected an object")
                continue
            more = info.get("specialists", [])
            if not isinstance(info.get("default"), str) or info["default"] not in self.manifests:
                self.problem(path, at + "/default: no such plugin")
            elif not isinstance(more, list):
                self.problem(path, at + "/specialists: expected an array")
            elif more:
                self.problem(path, at + "/specialists: a role takes one member")
            elif self.valid("role", {k: v for k, v in (("name", role), ("title", info.get("title"))) if v is not None},
                            path, at) and self.member(role, info["default"], path, at + "/default"):
                out[role] = [info["default"]]
        self.titles = {role: roles[role]["title"] for role in out}
        return out

    def specialty(self, role: str, plugin: str) -> Any:
        return GENERAL if plugin == self.defaults[role][0] else self.declared(plugin).get("specialty", GENERAL)

    def chosen(self, given: Any, crew: Dict[str, List[str]], path: Path, at: str) -> Dict[str, List[str]]:
        """{role: [the plugin filling it], none when it is off}: the crew, as a file's "roles" change it."""
        crew = dict(crew)
        if not isinstance(given, dict):
            self.problem(path, at + ": expected an object")
            return crew
        for role, value in given.items():
            here = "%s/%s" % (at, role)
            names = value if isinstance(value, list) else [value]
            if role not in self.defaults:
                self.problem(path, here + ": no such role")
            elif value == OFF:
                crew[role] = []
            elif value == self.defaults[role][0]:  # a role's own name means its default member
                crew[role] = self.defaults[role]
            elif not names or not all(isinstance(name, str) and (
                    name == self.defaults[role][0] or self.declared(name).get("role") == role) for name in names):
                self.problem(path, here + ": not a plugin that fills this role, nor a list of them, nor \"off\"")
            elif len(names) > 1:
                self.problem(path, here + ": a role takes one member")
            elif all(self.member(role, name, path, here) for name in names):
                crew[role] = names
        return crew

    def crews(self) -> Dict[str, Dict[str, Any]]:
        """{crew: its description and {role: members}}, the one the repository's crew.json names as it changes it."""
        out: Dict[str, Dict[str, Any]] = {
            CREW: {"description": "The crew of the ai_agency_plugins repository.", "roles": dict(self.defaults)}}
        path = self.root / CREWS
        for name, info in ((self.json(path) or {}) if path.is_file() else {}).items():
            if not isinstance(info, dict):
                self.problem(path, "/%s: expected an object" % name)
            else:
                out[name] = {"description": info.get("description"),
                             "roles": self.chosen(info.get("roles"), self.defaults, path, "/%s/roles" % name)}
        path = self.root / ROSTER
        data = self.json(path) if path.is_file() else {"roles": {}}
        if data is not None:
            name = data.get("crew", CREW)
            if not isinstance(name, str) or name not in out:
                self.problem(path, "/crew: no such crew")
            else:
                given = data.get("roles", {} if "crew" in data else None)
                out[name]["roles"] = self.chosen(given, out[name]["roles"], path, "/roles")
        return out

    def filling(self) -> None:
        """The role, member and crew records."""
        self.defaults = self.roles()
        crews = self.crews()
        for role, usual in self.defaults.items():
            names = crews[CREW]["roles"][role] or usual  # a role that is off is still a role
            first = names[0]
            self.add("role", {"name": role, "title": self.titles[role],
                              "description": self.manifests[first].get("description"),
                              "skills": sorted({skill for name in names for skill in self.skills[name]}),
                              "agents": sorted({agent for name in names for agent in self.agents[name]})},
                     self.root / "plugins" / first / "plugin.json")
        for plugin in sorted(self.manifests):
            role = next((role for role, usual in self.defaults.items() if plugin == usual[0]),
                        self.declared(plugin).get("role"))
            if isinstance(role, str) and role in self.defaults:
                self.add("member", {"name": plugin, "role": role, "specialty": self.specialty(role, plugin),
                                    "description": self.manifests[plugin].get("description"),
                                    "skills": sorted(self.skills[plugin]), "agents": sorted(self.agents[plugin])},
                         self.root / "plugins" / plugin / "plugin.json")
        path = self.root / CREWS
        for name, info in crews.items():
            record = {"name": name, "description": info["description"], "roles": [
                {"role": role, "member": member} for role in sorted(info["roles"]) for member in sorted(info["roles"][role])]}
            if self.valid("crew", record, path, "/%s" % name):
                self.records["crew"][name] = record

    def read(self) -> Records:
        for folder in sorted((self.root / "plugins").iterdir()):
            if folder.is_dir() and folder.name != "_template" and _has_files(folder):
                self.plugin(folder)
        self.shared()
        self.filling()
        if self.problems:
            raise SourceError("\n".join(dict.fromkeys(self.problems)))
        return self.records


def collect(root: Path) -> Records:
    """{kind: {name: record}} for the whole repository, every record valid; SourceError naming every problem."""
    return _Source(Path(root)).read()


def load(connection: Any, records: Records) -> Tuple[Dict[str, Dict[str, int]], List[str]]:
    """Bring the registry up to the records in one transaction: the counts per kind, and what only it holds."""
    counts = {}
    with connection.transaction():
        store.lock(connection)
        before = stored(connection)
        for kind in registry.KINDS:  # in this order each link's records exist before it
            count = counts[kind] = {"inserted": 0, "updated": 0, "unchanged": 0}
            for name, record in sorted(records[kind].items()):
                old = before[kind].get(name)
                count["inserted" if old is None else "unchanged" if old == record else "updated"] += 1
                if old != record:
                    store.write(connection, kind, record)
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
    source, why = releases.release_source(root)
    built: Dict[str, releases.Release] = {}
    if source is not None:
        try:
            built = releases.collect(root, source)
        except releases.ReleaseError as exc:
            log("Not done: the plugins could not be built for their releases: %s. %s" % (exc, NOTHING))
            return 1
    try:
        with store.session(env) as connection, connection.transaction():
            counts, extra = load(connection, records)
            published, unchanged = releases.publish(connection, built)
    except store.Unavailable as exc:
        log("Not done: %s %s" % (exc, NOTHING))
        return 1
    total = {what: sum(count[what] for count in counts.values()) for what in ("inserted", "updated", "unchanged")}
    line = "%(inserted)d inserted, %(updated)d updated, %(unchanged)d unchanged"
    log("Registry: " + line % total + ".")
    for kind in registry.KINDS:
        log("  %s: %s" % (kind, line % counts[kind]))
    if extra:
        log("In the registry but not in this repository (kept): %s." % ", ".join(extra))
    if source is None:
        log("Releases: none published, because %s. Seed from the default branch, in sync with origin, to "
            "publish them." % why)
    else:
        log("Releases: %d published, %d unchanged, from %s." % (len(published), len(unchanged), source[:7]))
        if published:
            log("  published: %s" % ", ".join(
                "%s %s" % (name, built[name].version) for name in published))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argparse.ArgumentParser(description=__doc__.split("\n\n")[0]).parse_args(argv)
    return run(Path.cwd(), log=lambda text: print(registry.printable(text)))


if __name__ == "__main__":
    sys.exit(main())
