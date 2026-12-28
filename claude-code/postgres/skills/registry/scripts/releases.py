"""Releases: every plugin's built files, published to the registry by seed.py and read back whole.

A release is one build of one plugin for one target (Claude Code), made from the commit's own files
(git archive, so nothing ignored or uncommitted, and git's file modes): every file of the bundle that
`apkit install` places, by its forward-slash path, with its bytes, its SHA-256 and its executable bit,
plus the target's install placements. Git stays where plugins are written and reviewed; a release is
published only from a checkout whose build is what the default branch holds (release_source), so the
registry never serves unmerged work. A plugin gets a new release when its files differ from its newest
one, so a second seed publishes nothing and a revert becomes the newest release again. Older releases
are kept, and their files stay readable.

The reads (list_releases, release_files, file_text, search) are what registry.py and the MCP server give,
in the registry's response shape: {"api_version": 1, "type": ..., ...}.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

TARGET = "claude-code"
BUILD_READS = ("plugins", "targets", "tools")  # what a build is made from: a change here changes a release
IGNORED_DIRS = {"__pycache__"}
IGNORED_SUFFIXES = (".pyc",)
SEARCH_LIMIT = 50
SNIPPETS = 3


class ReleaseError(Exception):
    """The releases cannot be built. The message says why."""


class File(NamedTuple):
    content: bytes
    executable: bool

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()

    @property
    def body(self) -> Optional[str]:
        """The file as text, for reading and search; None when it is not UTF-8 text."""
        if b"\x00" in self.content:
            return None
        try:
            return self.content.decode("utf-8")
        except UnicodeDecodeError:
            return None


class Release(NamedTuple):
    plugin: str
    version: str
    target: str
    source_commit: str
    placements: List[Dict[str, Any]]
    files: Dict[str, File]

    @property
    def content_hash(self) -> str:
        return content_hash(self.files)


# --- the build ---------------------------------------------------------------


def tree_files(folder: Path) -> Dict[str, File]:
    """{forward-slash path: File} for every file under folder, bytecode left out as builds leave it out."""
    out: Dict[str, File] = {}
    for path in sorted(Path(folder).rglob("*")):
        rel = path.relative_to(folder)
        if not path.is_file() or path.suffix in IGNORED_SUFFIXES or IGNORED_DIRS.intersection(rel.parts):
            continue
        executable = os.name != "nt" and bool(path.stat().st_mode & 0o111)
        out[rel.as_posix()] = File(path.read_bytes(), executable)
    return out


def content_hash(files: Mapping[str, File]) -> str:
    """One SHA-256 over every path, its bytes and its executable bit, in path order."""
    digest = hashlib.sha256()
    for path in sorted(files):
        entry = files[path]
        digest.update(json.dumps([path, entry.sha256, entry.executable]).encode("utf-8") + b"\n")
    return digest.hexdigest()


def manifest_version(path: Path) -> Optional[str]:
    try:
        version = json.loads(Path(path).read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return version if isinstance(version, str) and version else None


def placements(root: Path) -> List[Dict[str, Any]]:
    try:
        found = json.loads((root / "targets" / (TARGET + ".json")).read_text(encoding="utf-8"))["install"]["user"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ReleaseError("targets/%s.json has no user install placements (%s)" % (TARGET, type(exc).__name__))
    if not isinstance(found, list) or not found:
        raise ReleaseError("targets/%s.json has no user install placements" % TARGET)
    return found


def export(root: Path, commit: str, into: Path) -> None:
    """What a build reads, exactly as commit holds it: no ignored or uncommitted file, and git's file modes."""
    try:
        # bytes as committed: no line-ending conversion (Git for Windows sets core.autocrlf=true), or a seed from
        # Windows would store other bytes than one from Linux and publish every plugin again
        done = subprocess.run(["git", "-C", str(root), "-c", "core.autocrlf=false", "-c", "core.eol=lf", "archive",
                               "--format=tar", commit, "--", *BUILD_READS],
                              capture_output=True, stdin=subprocess.DEVNULL)
    except OSError as exc:
        raise ReleaseError("git could not be run (%s)" % type(exc).__name__)
    if done.returncode != 0:
        last = (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["no output"])[-1]
        raise ReleaseError("git archive failed: %s" % last)
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        for member in tar.getmembers():  # git's own archive, but a path must still stay inside the folder
            if member.name.startswith(("/", "\\")) or ".." in Path(member.name).parts or member.issym() or member.islnk():
                raise ReleaseError("the commit holds a path a release cannot keep: %s" % member.name)
        tar.extractall(str(into), **({"filter": "tar"} if hasattr(tarfile, "tar_filter") else {}))


def collect(root: Path, source_commit: str) -> Dict[str, Release]:
    """{plugin: Release}: a fresh Claude Code build of every plugin, from source_commit's files alone."""
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "source"
        source.mkdir()
        export(Path(root), source_commit, source)
        where = placements(source)
        dist = Path(tmp) / "dist"
        done = subprocess.run([sys.executable, "-m", "tools.apkit", "--root", str(source), "build", "--target", TARGET,
                               "--dist-dir", str(dist), "--skip-validate"], cwd=str(source), capture_output=True,
                              text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            last = ((done.stderr or done.stdout).strip().splitlines() or ["no output"])[-1]
            raise ReleaseError("the build failed: %s" % last)
        built = dist / TARGET
        out: Dict[str, Release] = {}
        for folder in sorted(built.iterdir()) if built.is_dir() else []:
            if not folder.is_dir():
                continue
            version = manifest_version(source / "plugins" / folder.name / "plugin.json")
            if version is None:
                raise ReleaseError("plugins/%s/plugin.json has no version" % folder.name)
            out[folder.name] = Release(folder.name, version, TARGET, source_commit, where, tree_files(folder))
    if not out:
        raise ReleaseError("the build made no plugin")
    return out


def _git(root: Path, *args: str) -> Tuple[int, str]:
    try:
        done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL)
    except OSError:
        return 127, ""
    return done.returncode, done.stdout.strip()


def release_source(root: Path) -> Tuple[Optional[str], Optional[str]]:
    """(the commit to publish from, None), or (None, why not): the checkout must be the default branch, with
    nothing uncommitted in what a build reads, and no commit origin lacks."""
    code, inside = _git(root, "rev-parse", "--is-inside-work-tree")
    if code != 0 or inside != "true":
        return None, "this folder is not a git checkout"
    code, head = _git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    default = head.split("/", 1)[1] if code == 0 and "/" in head else "main"
    code, branch = _git(root, "branch", "--show-current")
    if branch != default:
        return None, "the checkout is on %s, not the default branch %s" % (branch or "a detached HEAD", default)
    code, dirty = _git(root, "status", "--porcelain", "--untracked-files=all", "--", *BUILD_READS)
    if code != 0 or dirty:
        return None, "there are uncommitted changes under %s" % ", ".join(p + "/" for p in BUILD_READS)
    code, ahead = _git(root, "rev-list", "--count", "origin/%s..HEAD" % default)
    if code != 0:
        return None, "origin/%s is not known here: fetch it first" % default
    if ahead != "0":
        return None, "%s has commits origin does not have: push or pull first" % default
    code, behind = _git(root, "rev-list", "--count", "HEAD..origin/%s" % default)
    if code != 0 or behind != "0":
        return None, "%s is behind origin: pull first" % default
    code, commit = _git(root, "rev-parse", "HEAD")
    if code != 0 or len(commit) != 40:
        return None, "the commit could not be read"
    return commit, None


# --- the database ------------------------------------------------------------


def newest(connection: Any, target: str = TARGET) -> Dict[str, Tuple[int, str]]:
    """{plugin: (release id, content hash)} of each plugin's newest release."""
    rows = connection.execute(
        "SELECT DISTINCT ON (plugin) plugin, id, content_hash FROM registry.release WHERE target = %s "
        "ORDER BY plugin, id DESC", (target,)).fetchall()
    return {plugin: (release_id, digest) for plugin, release_id, digest in rows}


def publish(connection: Any, built: Mapping[str, Release]) -> Tuple[List[str], List[str]]:
    """Publish each release whose files differ from its plugin's newest, in one transaction:
    (the plugins published, the plugins unchanged)."""
    import store  # here, so the build and the tests of it need no database driver

    published, unchanged = [], []
    with connection.transaction():
        store.lock(connection)
        current = newest(connection)
        for name in sorted(built):
            release = built[name]
            digest = release.content_hash
            if current.get(name, (None, None))[1] == digest:
                unchanged.append(name)
                continue
            release_id = connection.execute(
                "INSERT INTO registry.release (plugin, version, target, source_commit, content_hash, placements, "
                "file_count) VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s) RETURNING id",
                (name, release.version, release.target, release.source_commit, digest,
                 json.dumps(release.placements), len(release.files))).fetchone()[0]
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO registry.release_file (release, path, sha256, executable, content, body) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    [(release_id, path, entry.sha256, entry.executable, entry.content, entry.body)
                     for path, entry in sorted(release.files.items())])
            published.append(name)
    return published, unchanged


def _plugin(plugin: Any, required: bool = True) -> Optional[str]:
    import store
    if plugin is None and not required:
        return None
    if not isinstance(plugin, str) or not plugin:
        raise store.Refused("name the plugin: plugin must be text")
    return plugin


def _release_id(value: Any) -> Optional[int]:
    import store
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise store.Refused("release must be a release id, a whole number from 1")
    return value


RELEASE_COLUMNS = ("id", "plugin", "version", "target", "source_commit", "content_hash", "placements", "file_count",
                   "published_at")


def _release_row(row: Tuple[Any, ...]) -> Dict[str, Any]:
    out = dict(zip(RELEASE_COLUMNS, row))
    out["published_at"] = out["published_at"].isoformat()
    return out


def _pick(connection: Any, plugin: str, release: Optional[int]) -> Dict[str, Any]:
    """The named release of plugin, or its newest; Refused when there is none."""
    import store
    where, args = ("plugin = %s AND target = %s AND id = %s", (plugin, TARGET, release)) if release else (
        "plugin = %s AND target = %s", (plugin, TARGET))
    row = connection.execute("SELECT %s FROM registry.release WHERE %s ORDER BY id DESC LIMIT 1"
                             % (", ".join(RELEASE_COLUMNS), where), args).fetchone()
    if row is None:
        raise store.Refused("there is no release %sof %s in the registry" % (
            "%d " % release if release else "", json.dumps(plugin)))
    return _release_row(row)


def list_releases(plugin: Any = None, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """Every release, newest first; only plugin's when one is named."""
    import store
    plugin = _plugin(plugin, required=False)
    with store.reading(env) as connection:
        rows = connection.execute(
            "SELECT %s FROM registry.release WHERE target = %%s%s ORDER BY plugin COLLATE \"C\", id DESC"
            % (", ".join(RELEASE_COLUMNS), " AND plugin = %s" if plugin else ""),
            (TARGET, plugin) if plugin else (TARGET,)).fetchall()
    return {"api_version": store.API_VERSION, "type": "release", "items": [_release_row(row) for row in rows]}


def release_files(plugin: Any, release: Any = None, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """A release (the plugin's newest unless one is named) and its files: path, SHA-256, size, executable."""
    import store
    plugin, release = _plugin(plugin), _release_id(release)
    with store.reading(env) as connection:
        found = _pick(connection, plugin, release)
        rows = connection.execute(
            "SELECT path, sha256, octet_length(content), executable FROM registry.release_file WHERE release = %s "
            "ORDER BY path COLLATE \"C\"", (found["id"],)).fetchall()
    found["files"] = [{"path": path, "sha256": digest, "bytes": size, "executable": executable}
                      for path, digest, size, executable in rows]
    return {"api_version": store.API_VERSION, "type": "release", "item": found}


def file_text(plugin: Any, path: Any, release: Any = None, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """One file of a release (the plugin's newest unless one is named), as text."""
    import store
    plugin, release = _plugin(plugin), _release_id(release)
    if not isinstance(path, str) or not path:
        raise store.Refused("name the file: path must be text, e.g. skills/<skill>/SKILL.md")
    with store.reading(env) as connection:
        found = _pick(connection, plugin, release)
        row = connection.execute("SELECT sha256, body FROM registry.release_file WHERE release = %s AND path = %s",
                                 (found["id"], path)).fetchone()
    if row is None:
        raise store.Refused("release %d of %s has no file %s" % (found["id"], json.dumps(plugin), json.dumps(path)))
    if row[1] is None:
        raise store.Refused("%s is not a text file" % json.dumps(path))
    item = {"plugin": plugin, "release": found["id"], "version": found["version"], "path": path, "sha256": row[0],
            "text": row[1]}
    return {"api_version": store.API_VERSION, "type": "file", "item": item}


def snippet(line: str, wanted: str, width: int = 200) -> str:
    """The line, or the part of it around the first match when it is longer than width."""
    line = line.strip()
    if len(line) <= width:
        return line
    start = max(0, min(line.lower().find(wanted) - width // 3, len(line) - width))
    return line[start:start + width]


def search(phrase: Any, plugin: Any = None, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """The files of each plugin's newest release that contain phrase (any case), with the first lines that do."""
    import store
    if not isinstance(phrase, str) or not phrase.strip():
        raise store.Refused("give the phrase to search for")
    if "\n" in phrase or "\r" in phrase:
        raise store.Refused("search for one line at a time: the phrase has a line break")
    plugin = _plugin(plugin, required=False)
    with store.reading(env) as connection:
        rows = connection.execute(
            "SELECT r.plugin, r.id, r.version, f.path, f.body FROM registry.release_file f "
            "JOIN registry.release r ON r.id = f.release "
            "WHERE r.id IN (SELECT DISTINCT ON (plugin) id FROM registry.release WHERE target = %s "
            "ORDER BY plugin, id DESC) AND f.body IS NOT NULL AND strpos(lower(f.body), lower(%s)) > 0"
            "{only} ORDER BY r.plugin COLLATE \"C\", f.path COLLATE \"C\" LIMIT %s".format(only=" AND r.plugin = %s" if plugin else ""),
            (TARGET, phrase, *([plugin] if plugin else []), SEARCH_LIMIT + 1)).fetchall()
    wanted = phrase.lower()
    items = []
    for name, release_id, version, path, body in rows[:SEARCH_LIMIT]:
        lines = [{"line": number, "text": snippet(line, wanted)} for number, line in enumerate(body.splitlines(), 1)
                 if wanted in line.lower()][:SNIPPETS]
        items.append({"plugin": name, "release": release_id, "version": version, "path": path, "lines": lines})
    return {"api_version": store.API_VERSION, "type": "match", "phrase": phrase, "items": items,
            "truncated": len(rows) > SEARCH_LIMIT}


# --- a skill's content, by its name (#336) -------------------------------------------------------------------

SKILL_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*\Z")


def _skill(skill: Any) -> str:
    import store
    if not isinstance(skill, str) or not SKILL_NAME.match(skill) or len(skill) > 64:
        raise store.Refused("name the skill: lowercase letters, digits and single hyphens, e.g. pr-review")
    return skill


def _skill_path(path: Any) -> str:
    """A path inside a skill's folder, e.g. SKILL.md or scripts/check.py; Refused for one that leaves it."""
    import store
    if path is None:
        return "SKILL.md"
    parts = path.split("/") if isinstance(path, str) else []
    if not parts or "\\" in path or any(part in ("", ".", "..") for part in parts):
        raise store.Refused("name a file inside the skill's folder, e.g. SKILL.md or scripts/<file>")
    return path


def _skill_rows(connection: Any, skill: str, plugin: Optional[str], columns: str, where: str = "",
                args: Tuple[Any, ...] = ()) -> List[Tuple[Any, ...]]:
    """The skill's rows in registry.skill_file; Refused when the registry has no such skill or no release of it."""
    import store
    if connection.execute("SELECT 1 FROM registry.skill WHERE name = %s", (skill,)).fetchone() is None:
        raise store.Refused("there is no skill %s in the registry" % json.dumps(skill))
    rows = connection.execute(
        "SELECT %s FROM registry.skill_file WHERE skill = %%s%s%s ORDER BY plugin COLLATE \"C\", file COLLATE \"C\""
        % (columns, " AND plugin = %s" if plugin else "", where),
        (skill, *([plugin] if plugin else []), *args)).fetchall()
    if not rows and not where:
        raise store.Refused("no published release %sships the skill %s yet" % (
            "of %s " % json.dumps(plugin) if plugin else "", json.dumps(skill)))
    return rows


def skill_files(skill: Any, plugin: Any = None, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """The files of a skill in the newest release of every plugin that ships it, and whether the copies are the same."""
    import store
    skill, plugin = _skill(skill), _plugin(plugin, required=False)
    with store.reading(env) as connection:
        rows = _skill_rows(connection, skill, plugin, "plugin, release, version, file, sha256, bytes, executable")
    shipped: Dict[str, Dict[str, Any]] = {}
    for name, release_id, version, path, digest, size, executable in rows:
        entry = shipped.setdefault(name, {"plugin": name, "release": release_id, "version": version, "files": []})
        entry["files"].append({"path": path, "sha256": digest, "bytes": size, "executable": executable})
    copies = list(shipped.values())
    identical = all(entry["files"] == copies[0]["files"] for entry in copies)
    item = {"skill": skill, "identical": identical, "plugins": [
        {key: entry[key] for key in ("plugin", "release", "version")} for entry in copies]}
    if identical:
        item["files"] = copies[0]["files"]
    else:
        item["copies"] = copies
    return {"api_version": store.API_VERSION, "type": "skill-files", "item": item}


def skill_file(skill: Any, path: Any = None, plugin: Any = None, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """One file of a skill as text, SKILL.md by default: once, when every plugin ships the same bytes."""
    import store
    skill, path, plugin = _skill(skill), _skill_path(path), _plugin(plugin, required=False)
    with store.reading(env) as connection:
        _skill_rows(connection, skill, plugin, "1")
        rows = _skill_rows(connection, skill, plugin, "plugin, release, version, sha256, body", " AND file = %s",
                           (path,))
    if not rows:
        raise store.Refused("the skill %s has no file %s%s" % (json.dumps(skill), json.dumps(path), (
            " in %s" % json.dumps(plugin)) if plugin else ""))
    digests = sorted({digest for _, _, _, digest, _ in rows})
    if len(digests) > 1:
        raise store.Refused("the plugins ship different copies of %s in the skill %s (%s): name one with --plugin" % (
            json.dumps(path), json.dumps(skill), ", ".join(name for name, _, _, _, _ in rows)))
    name, release_id, version, digest, body = rows[0]
    if body is None:
        raise store.Refused("%s is not a text file" % json.dumps(path))
    item = {"skill": skill, "path": path, "sha256": digest, "text": body,
            "plugins": [{"plugin": n, "release": r, "version": v} for n, r, v, _, _ in rows]}
    return {"api_version": store.API_VERSION, "type": "skill-file", "item": item}
