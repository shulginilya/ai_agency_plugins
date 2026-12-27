"""check.py --from-db: compare the installed plugins with the newest releases the database holds, and install them.

The releases are what /postgres:seed publishes from the plugins repo's default branch: every built file of
every plugin, with its SHA-256 and executable bit, and the placements that say where a bundle goes. This
reads them through this skill's own copies of the postgres-layer and project-env skills, so it needs no
clone of the plugins repo and no other plugin installed.

Before a plugin is written, every stored file is checked against its own SHA-256 and the whole release
against its content hash, and its paths must stay inside the bundle. A release that fails any check is
refused and nothing of it is written. A release that passes is written to a folder beside the install,
then swapped in, so a failure part-way leaves the old install as it was.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterator, List, Mapping, NamedTuple, Optional, Tuple

HERE = Path(__file__).resolve().parent
TARGET = "claude-code"
BUNDLE = "__bundle__"
IGNORED_DIRS = {"__pycache__"}
IGNORED_SUFFIXES = (".pyc",)
MAX_FILES = 8
DEFAULT_CREW = "default"


class Unavailable(Exception):
    """The database cannot be read. The message says what to do and never holds the connection string."""


class Refused(Exception):
    """A release that must not be installed. The message says why."""


class Release(NamedTuple):
    id: int
    plugin: str
    version: str
    source_commit: str
    content_hash: str
    placements: List[Dict[str, Any]]
    files: Dict[str, Tuple[str, bool]]  # path: (sha256, executable)


def _layer_scripts() -> Path:
    """The postgres-layer skill's scripts: beside this skill, once built and in _shared in the source alike."""
    scripts = HERE.parent.parent / "postgres-layer" / "scripts"
    if (scripts / "pgconfig.py").is_file():
        return scripts
    raise Unavailable("the postgres-layer skill is not beside this one. Reinstall plugin-maintainer.")


def _pgconfig() -> Any:
    scripts = str(_layer_scripts())
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import pgconfig
    return pgconfig


def setup_hint() -> str:
    try:
        script = _layer_scripts() / "pg_setup.py"
    except Unavailable:
        return "set up the Postgres layer"
    return "run `python %s` in your own terminal" % script


@contextlib.contextmanager
def reading(env: Mapping[str, str] = os.environ) -> Iterator[Any]:
    """A read-only, repeatable-read transaction on the database. Every failure becomes an Unavailable."""
    pgconfig = _pgconfig()
    try:
        found = pgconfig.uri(env)
        uri = pgconfig.connection(found, env) if found else None
    except pgconfig.ConfigError as exc:
        raise Unavailable("%s." % str(exc).rstrip("."))
    if uri is None:
        raise Unavailable("no database is connected yet. To connect one, %s, then run this again." % setup_hint())
    pgconfig.add_driver_path(env)
    try:
        import psycopg
    except ImportError:
        raise Unavailable("the Postgres driver is not installed. To install it, %s, then run this again."
                          % setup_hint())
    try:
        with psycopg.connect(uri, connect_timeout=10, autocommit=True, client_encoding="utf8") as connection:
            with connection.transaction():
                connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                yield connection
    except (psycopg.errors.UndefinedTable, psycopg.errors.InvalidSchemaName) as exc:
        raise Unavailable("the database holds no releases yet. Publish them with /postgres:seed from the plugins "
                          "repo, then run this again.") from exc
    except psycopg.Error as exc:
        first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        first = first.replace(uri, "the connection string")  # libpq quotes a URI it cannot parse
        raise Unavailable("%s." % pgconfig.redact(first, uri).rstrip(".")) from exc


def newest(connection: Any, target: str = TARGET) -> List[Release]:
    """The newest release of every plugin for target, with each file's hash but not its bytes."""
    rows = connection.execute(
        "SELECT DISTINCT ON (plugin) id, plugin, version, source_commit, content_hash, placements "
        "FROM registry.release WHERE target = %s ORDER BY plugin, id DESC", (target,)).fetchall()
    files: Dict[int, Dict[str, Tuple[str, bool]]] = {row[0]: {} for row in rows}
    if rows:
        for release, path, sha, executable in connection.execute(
                "SELECT release, path, sha256, executable FROM registry.release_file WHERE release = ANY(%s)",
                ([row[0] for row in rows],)).fetchall():
            files[release][path] = (sha, bool(executable))
    out = []
    for id_, plugin, version, commit, digest, placements in rows:
        if isinstance(placements, str):
            placements = json.loads(placements)
        out.append(Release(id_, plugin, version, commit, digest, placements, files[id_]))
    return sorted(out, key=lambda r: r.plugin)


def contents(connection: Any, release: int) -> Dict[str, Tuple[str, bool, bytes]]:
    """Every file of one release: path: (stored sha256, executable, bytes)."""
    return {path: (sha, bool(executable), bytes(content)) for path, sha, executable, content in connection.execute(
        "SELECT path, sha256, executable, content FROM registry.release_file WHERE release = %s",
        (release,)).fetchall()}


def crew_roles(connection: Any, crew: str = DEFAULT_CREW) -> Optional[Dict[str, str]]:
    """{member plugin: role title} on the registry's default crew, or None when the registry cannot say."""
    try:
        with connection.transaction():  # a savepoint: a missing table must not end the release read
            rows = connection.execute(
                "SELECT c.member, coalesce(r.title, r.name) FROM registry.crew_member c "
                "JOIN registry.role r ON r.name = c.role WHERE c.crew = %s", (crew,)).fetchall()
    except Exception:  # noqa: BLE001  any failure only makes the column unknown
        return None
    return {str(member): str(title) for member, title in rows} or None


# --- comparing ------------------------------------------------------------------------------------------


def installed_files(folder: Path) -> Dict[str, str]:
    """{forward-slash path: sha256} for every file of an install, bytecode left out as builds leave it out."""
    out = {}
    for path in folder.rglob("*"):
        if not path.is_file() or path.suffix in IGNORED_SUFFIXES:
            continue
        rel = path.relative_to(folder)
        if IGNORED_DIRS.intersection(rel.parts):
            continue
        out[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def installed_version(folder: Path) -> Optional[str]:
    try:
        return str(json.loads((folder / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def differences(release: Release, folder: Path) -> List[str]:
    """Paths that differ from the release, are only in it, or are only installed; sorted."""
    have = installed_files(folder)
    want = {path: sha for path, (sha, _) in release.files.items()}
    diffs = set(have).symmetric_difference(want)
    diffs.update(path for path in set(have) & set(want) if have[path] != want[path])
    return sorted(diffs)


def state(release: Release, skills: Path) -> Tuple[str, Optional[str], List[str]]:
    """("up to date" | "stale" | "not installed", installed version, differing paths)."""
    folder = skills / release.plugin
    if not folder.is_dir():
        return "not installed", None, []
    version = installed_version(folder)
    changed = differences(release, folder)
    return ("up to date" if not changed and version == release.version else "stale"), version, changed


def report(releases: List[Release], skills: Path, roles: Optional[Dict[str, str]]) -> Tuple[str, bool]:
    rows, stale, missing, diffs, crew, not_crew = [], [], [], {}, [], []
    for release in releases:
        status, version, changed = state(release, skills)
        if roles is None:
            membership = "?"
        elif release.plugin in roles:
            membership = "yes: %s" % roles[release.plugin]
        else:
            membership = "no"
        if status != "not installed" and roles is not None:
            (crew if release.plugin in roles else not_crew).append(release.plugin)
        rows.append("| %s | %s | %s | %s | %s | %s |" % (
            release.plugin, membership, version or ("-" if status == "not installed" else "?"), release.version,
            "-" if status == "not installed" else ("identical" if not changed else "differs"), status))
        if status == "stale":
            stale.append(release.plugin)
        elif status == "not installed":
            missing.append(release.plugin)
        if changed:
            diffs[release.plugin] = changed
    commits = sorted({r.source_commit[:7] for r in releases})
    lines = ["Source: the database's newest releases for %s (%d plugins, from %s)."
             % (TARGET, len(releases), ", ".join(commits) or "no commit"), ""]
    if not releases:
        lines.append("The database holds no release for %s. Publish them with /postgres:seed from the plugins repo."
                     % TARGET)
        return "\n".join(lines) + "\n", False
    lines += ["| Plugin | Crew | Installed | Release | Files | Status |",
              "| --- | --- | --- | --- | --- | --- |"] + rows + [""]
    installed = len(releases) - len(missing)
    verdict = ("%d of %d installed stale: %s." % (len(stale), installed, ", ".join(stale)) if stale
               else "All %d installed up to date." % installed)
    if missing:
        verdict += " Not installed: %s." % ", ".join(missing)
    lines.append(verdict)
    if roles is not None:
        def group(names: List[str]) -> str:
            return "%d (%s)" % (len(names), ", ".join(names)) if names else "0"
        lines.append("Crew: %s; not crew: %s." % (group(crew), group(not_crew)))
    if diffs:
        lines += ["", "Differing files (release vs installed):"]
        for name, changed in diffs.items():
            more = len(changed) - MAX_FILES
            lines.append("- %s: %s%s" % (name, ", ".join(changed[:MAX_FILES]),
                                         " … and %d more" % more if more > 0 else ""))
    if roles is None:
        lines += ["", "Notes:", "- The registry has no %s crew, so the Crew column is unknown." % DEFAULT_CREW]
    return "\n".join(lines) + "\n", not stale


# --- installing -----------------------------------------------------------------------------------------


def _safe(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return (bool(parts) and not path.startswith("/") and "\\" not in path and "//" not in path
            and ".." not in parts and not any(":" in part for part in parts))  # a drive in any part resets a join on Windows


def bundle_dest(release: Release, skills_default: Path) -> Path:
    """Where the release's one bundle placement puts it; Refused for any placement this installer cannot make."""
    placements = release.placements
    if (not isinstance(placements, list) or len(placements) != 1 or not isinstance(placements[0], dict)
            or placements[0].get("component") != BUNDLE or placements[0].get("mode") not in ("bundle", "tree")):
        raise Refused("its placements %s are not one bundle placement, which is all this installer makes"
                      % json.dumps(placements))
    dest = Path(os.path.expanduser(str(placements[0].get("dest", "")).replace("{plugin}", release.plugin)))
    if dest != skills_default / release.plugin:
        raise Refused("its placement puts it in %s, not %s" % (dest, skills_default / release.plugin))
    return dest


def verified(release: Release, files: Dict[str, Tuple[str, bool, bytes]]) -> Dict[str, Tuple[bool, bytes]]:
    """The release's files once every byte matches its hash and the whole matches the release; else Refused."""
    if set(files) != set(release.files):
        raise Refused("its stored files are not the files it lists")
    digest = hashlib.sha256()
    for path in sorted(files):
        sha, executable, content = files[path]
        if not _safe(path):
            raise Refused("its path %r leaves the bundle" % path)
        if hashlib.sha256(content).hexdigest() != sha:
            raise Refused("the stored bytes of %s do not match its SHA-256" % path)
        digest.update(json.dumps([path, sha, executable]).encode("utf-8") + b"\n")
    if digest.hexdigest() != release.content_hash:
        raise Refused("its files do not match its content hash")
    return {path: (executable, content) for path, (_, executable, content) in files.items()}


def write_bundle(dest: Path, files: Dict[str, Tuple[bool, bytes]]) -> None:
    """Write the bundle beside dest, then swap it in; on any failure dest is left as it was."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".%s.from-db-" % dest.name, dir=str(dest.parent)))
    old = None
    try:
        for path, (executable, content) in files.items():
            target = staging.joinpath(*PurePosixPath(path).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            if os.name != "nt":
                os.chmod(str(target), 0o755 if executable else 0o644)
        if dest.exists() or dest.is_symlink():
            old = dest.parent / (".%s.old-%s" % (dest.name, os.urandom(4).hex()))
            os.replace(str(dest), str(old))
        try:
            os.replace(str(staging), str(dest))
        except OSError:
            if old is not None:
                os.replace(str(old), str(dest))
                old = None
            raise
    finally:
        shutil.rmtree(str(staging), ignore_errors=True)
        if old is not None:
            if old.is_symlink() or old.is_file():
                old.unlink()
            else:
                shutil.rmtree(str(old), ignore_errors=True)


def install(connection: Any, release: Release, skills_default: Path) -> None:
    """Install one release, or raise Refused having written nothing."""
    dest = bundle_dest(release, skills_default)
    write_bundle(dest, verified(release, contents(connection, release.id)))


# --- the command ----------------------------------------------------------------------------------------


def run(skills: Path, default_skills: Path, update: bool, env: Mapping[str, str] = os.environ) -> int:
    """Print the report against the database, and with update install the stale and missing plugins."""
    try:
        with reading(env) as connection:
            releases = newest(connection)
            roles = crew_roles(connection)
    except Unavailable as exc:
        print("Not checked: %s Nothing was written." % exc)
        return 2
    text, ok = report(releases, skills, roles)
    sys.stdout.write(text)
    if not update:
        return 0 if ok else 1
    todo = [(r, state(r, skills)[0]) for r in releases]
    todo = [(r, status) for r, status in todo if status != "up to date"]
    if not todo:
        return 0 if ok else 1
    if skills.resolve() != default_skills.resolve():
        print("\nNot updating: the skills dir %s is not %s, where the releases install." % (skills, default_skills))
        return 1
    updated, installed, failed = [], [], []
    try:
        with reading(env) as connection:
            for release, status in todo:
                try:
                    install(connection, release, default_skills)
                except Refused as exc:
                    failed.append((release.plugin, "refused release %d: %s; nothing of it was written"
                                   % (release.id, exc)))
                    continue
                except OSError as exc:
                    failed.append((release.plugin, "could not write it (%s); the old install is kept" % exc))
                    continue
                (installed if status == "not installed" else updated).append(
                    "%s %s" % (release.plugin, release.version))
    except Unavailable as exc:
        failed.append(("the rest", "the database could not be read: %s" % exc))
    print()
    if updated:
        print("Updated: %s." % ", ".join(updated))
    if installed:
        print("Installed: %s." % ", ".join(installed))
    for name, why in failed:
        print("Failed: %s: %s" % (name, why))
    try:
        with reading(env) as connection:
            text, ok = report(newest(connection), skills, crew_roles(connection))
    except Unavailable as exc:
        print("\nNot re-checked: %s" % exc)
        return 1
    print("\nAfter the update:\n")
    sys.stdout.write(text)
    if updated or installed:
        print("\nRun /reload-plugins to load the %s plugins in this session."
              % " and ".join(w for w, names in (("updated", updated), ("new", installed)) if names))
    return 0 if ok and not failed else 1
