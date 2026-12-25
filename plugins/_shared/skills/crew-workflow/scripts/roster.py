#!/usr/bin/env python3
"""This repository's crew: which plugins fill each crew role, or that the role is off.

    python roster.py show [--brief]                   # the crew in use: one aligned table, a row per command; --brief: per member
    python roster.py use CREW                         # switch to a named crew: default, typescript
    python roster.py for PATH... --role R --step S    # the command to run for those paths, per member
    python roster.py for --changed BASE [--head REF] --role R --step S    # the same, for a branch's changed files
    python roster.py add PLUGIN [--role ROLE]         # make a plugin the role's member, in place of the one there
    python roster.py remove ROLE|PLUGIN               # take a role, or one of its members, off this crew

The roster lives in the repository's .claude/crew.json, in its main folder: a ticket worktree
(`git worktree add`) reads and changes that one, or its own when the main folder has none. A change
applies as soon as it is written, with nothing to commit: when git does not track the file, writing
it adds it to the repository's .git/info/exclude, so git does not list it. A team that wants one
crew for everyone commits it, and from then on git shows its changes as usual. Git does not keep an
excluded file from a pull: one that brings a committed crew.json replaces the local crew without a
word, so `show` says so when the file is committed and still in .git/info/exclude.

    {"crew": "typescript", "roles": {"designer": "off"}}

"crew" is one of the crews in crews.json beside this script; without it, default. "roles"
changes single roles on top of it. A role takes "off" or one member: every crew role has one member.
A role neither names keeps its default members, so no file means the full
default crew. A role's own name ("developer": "developer") means its default
member too; a list of one is taken as written, a list of more does not count. Which plugins can fill which role, with
which specialty and commands, is members.json beside this script (compiled from
each plugin's "crew" declaration).

Who takes a path: the nearest folder above it with a project file decides. A
specialist's file there (package.json) gives the specialist, anything else the
general member. Code in a language that is not the specialist's is not its work, nor is a
folder inside its project that is mostly in one. A folder with both kinds of project file goes
by its code, and so does everything in it that is not code.
A step for the whole change (ship, verify, ...) goes to the general member. Every crew
role has one member, so the role's member is the one `for` gives. Paths are relative to the repository's root.

Exit 0 done, 1 a request that names no crew member, role, step or path of this
repository (nothing written), 2 not in a repository, a .claude/crew.json that can't
be read (never overwritten), or a ref git does not know.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

MEMBERS = Path(__file__).resolve().parent / "members.json"
CREWS = MEMBERS.with_name("crews.json")
CONFIG = Path(".claude") / "crew.json"
OFF = "off"
DEFAULT_CREW = "default"
GENERAL = "general"
# a project file that starts a project of its own: the nearest one above a path decides who takes it
PROJECT_FILES = ("pyproject.toml", "setup.py", "requirements.txt", "Pipfile", "go.mod", "Cargo.toml", "Gemfile",
                 "composer.json", "pom.xml", "build.gradle", "build.gradle.kts", "mix.exs")
# the endings that say which language a file is in; any other file (.md, .css, .json) belongs to its project
CODE = frozenset(".py .pyi .ipynb .go .rs .rb .php .java .kt .cs .swift .c .cc .cpp .h .hpp .ex .exs .scala "
                 ".ts .tsx .mts .cts .js .jsx .mjs .cjs".split())
NOT_OURS = frozenset(("node_modules", "dist", "build", "vendor", "venv", "__pycache__"))
SHOWN_PATHS = 5
Config = Dict[str, Union[str, List[str]]]
PLUGIN_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def shown(name: str) -> str:
    """A plugin name from the repository's crew.json as it may be printed, or "a plugin".

    The file is the checked-out repository's, so its text is never echoed unless it looks
    like a plugin name: nothing in it may read as a hook line of its own, or fail on a
    console that is not UTF-8.
    """
    return name if PLUGIN_NAME.fullmatch(name) else "a plugin"


def load_members(path: Path = MEMBERS) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def find_root(start: Optional[Path] = None) -> Optional[Path]:
    """The repository containing `start` (the current folder): the nearest folder with a .git."""
    here = (start or Path.cwd()).resolve()
    for d in (here, *here.parents):
        if (d / ".git").exists():
            return d
    return None


def _common_dir(root: Path) -> Optional[Path]:
    """The repository's own .git folder, shared by all its worktrees, or None when it can't be found."""
    dot = root / ".git"
    if dot.is_dir():
        return dot
    try:
        found = re.match(r"gitdir:\s*(.+)", dot.read_text(encoding="utf-8").strip())
        if not found:
            return None
        gitdir = (root / found.group(1).strip()).resolve()
        common = gitdir / "commondir"
        return (gitdir / common.read_text(encoding="utf-8").strip()).resolve() if common.is_file() else gitdir
    except (OSError, ValueError):  # unreadable, or not text: no worktree to follow
        return None


def main_root(root: Path) -> Path:
    """The repository's main folder: `root` itself, or for a linked worktree the folder it was made from."""
    common = _common_dir(root)
    if common is not None and common.name == ".git" and common.parent != root and (common.parent / ".git").is_dir():
        return common.parent
    return root


def config_path(root: Path) -> Path:
    """The crew.json that counts for `root`: the main folder's, or a worktree's own when the main has none."""
    main = main_root(root) / CONFIG
    return root / CONFIG if not main.is_file() and (root / CONFIG).is_file() else main


EXCLUDED = "/" + CONFIG.as_posix()  # the line keep_out_of_git puts in .git/info/exclude


def _git_ok(root: Path, *args: str) -> bool:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False).returncode == 0
    except OSError:
        return False


def _tracked(root: Path) -> bool:
    return _git_ok(root, "ls-files", "--error-unmatch", "--", CONFIG.as_posix())


def _excluded(common: Path) -> bool:
    try:
        return EXCLUDED in (common / "info" / "exclude").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return False


def keep_out_of_git(root: Path) -> None:
    """Have git not list .claude/crew.json, unless the repository tracks it or ignores it already."""
    common = _common_dir(root)
    if common is None or _tracked(root) or _git_ok(root, "check-ignore", "-q", "--", CONFIG.as_posix()):
        return
    path = common / "info" / "exclude"
    line = EXCLUDED
    try:
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if line in text.splitlines():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(("" if not text or text.endswith("\n") else "\n") + line + "\n")
    except OSError:
        pass  # the crew still changed; git only lists the file


def committed_note(root: Path) -> Optional[str]:
    """What to say when the crew file is committed now, though this folder kept it out of git: a pull or
    checkout that brought it replaced the crew set here, and git said nothing."""
    main = main_root(root)
    common = _common_dir(main)
    if common is None or not _excluded(common) or not _tracked(main):
        return None
    return ("Note: .claude/crew.json is committed in this repository, though .git/info/exclude still keeps it "
            "out of git here. A pull or checkout that brought it replaced any crew set in this folder before, "
            "without a warning; this is the committed crew. Its changes now show in git: commit them to share "
            "them, and remove the /.claude/crew.json line from .git/info/exclude.")


def _entry(value: Any) -> bool:
    return isinstance(value, str) or (isinstance(value, list) and all(isinstance(v, str) for v in value))


def load_crews(path: Path = CREWS) -> Dict[str, Config]:
    """{crew: what it changes of the default members, as a crew.json's "roles" would}."""
    return {name: info["roles"] for name, info in json.loads(path.read_text(encoding="utf-8")).items()}


def _read_file(root: Path) -> Tuple[Any, Config, Optional[str]]:
    """(the crew the file names, its roles, None), or the default crew, {} and why it could not be read."""
    path = config_path(root)
    if not path.is_file():
        return DEFAULT_CREW, {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        roles = data.get("roles", {} if "crew" in data else None) if isinstance(data, dict) else None
        if not isinstance(roles, dict) or not all(_entry(v) for v in roles.values()):
            raise ValueError('expected {"roles": {"<role>": "<plugin>", ["<plugin>", ...] or "off"}}')
    except (OSError, ValueError, RecursionError) as exc:
        return DEFAULT_CREW, {}, "%s could not be read (%s)" % (CONFIG.as_posix(), str(exc).splitlines()[0][:120])
    return data.get("crew", DEFAULT_CREW), {str(k): v for k, v in roles.items()}, None


def read_crew(root: Path) -> Tuple[str, Config, Optional[str]]:
    """(the crew in use, {role: plugin, list of plugins or "off"} as that crew and the file's own roles give
    it, None), or the default crew, {} and why the file does not count."""
    crew, roles, error = _read_file(root)
    if error:
        return DEFAULT_CREW, {}, error
    crews = load_crews()
    if not isinstance(crew, str) or crew not in crews:
        return DEFAULT_CREW, {}, "%s names no crew of this plugin (crews: %s)" % (CONFIG.as_posix(), ", ".join(crews))
    return crew, {**crews[crew], **roles}, None


def read_config(root: Path) -> Tuple[Config, Optional[str]]:
    """What read_crew gives, without the crew's name."""
    return read_crew(root)[1:]


def fills(members: Dict[str, Any], role: str, plugin: str) -> bool:
    return plugin == members["roles"][role]["default"] or members["plugins"].get(plugin, {}).get("role") == role


def specialty(members: Dict[str, Any], role: str, plugin: str) -> str:
    if plugin == members["roles"][role]["default"]:
        return GENERAL
    return str(members["plugins"][plugin].get("specialty", GENERAL))


def defaults(members: Dict[str, Any], role: str) -> List[str]:
    """The role's members where no crew.json says otherwise, the general one first."""
    info = members["roles"][role]
    return [info["default"]] + list(info.get("specialists", []))


def _chosen(members: Dict[str, Any], role: str, value: Union[str, List[str]]) -> Optional[List[str]]:
    """The members a crew.json entry gives the role ([] when off), or None when it can't stand."""
    if value == OFF:
        return []
    if value == members["roles"][role]["default"]:
        return defaults(members, role)
    names = [value] if isinstance(value, str) else value
    if not names or len(names) > 1 or not all(fills(members, role, n) for n in names):
        return None
    if len({specialty(members, role, n) for n in names}) < len(names):
        return None
    return list(names)


def effective(members: Dict[str, Any], config: Config) -> Dict[str, List[str]]:
    """{role: the plugins filling it, none when it is off}, every role, in order."""
    out: Dict[str, List[str]] = {}
    for role in members["roles"]:
        chosen = _chosen(members, role, config[role]) if role in config else None
        out[role] = defaults(members, role) if chosen is None else chosen
    return out


def steps_of(members: Dict[str, Any], role: str, plugin: str) -> Dict[str, str]:
    if plugin == members["roles"][role]["default"]:
        return dict(members["roles"][role]["steps"])
    return dict(members["plugins"][plugin]["steps"])


def _general_first(members: Dict[str, Any], role: str, names: List[str]) -> List[str]:
    return sorted(names, key=lambda n: specialty(members, role, n) != GENERAL)


def step_command(members: Dict[str, Any], config: Config, role: str, step: str) -> Optional[str]:
    """The command that runs `step` for the whole change on this crew, or None when no member does it."""
    for plugin in _general_first(members, role, effective(members, config).get(role, [])):
        if step in steps_of(members, role, plugin):
            return steps_of(members, role, plugin)[step]
    return None


def _code_in(root: Path, folder: Path, named: Set[str], tree: Optional[Set[str]]) -> List[str]:
    """The ending of every code file in the folder and below it: on the disk and `named`, whether written
    yet or not, or in a branch's `tree`. Dependencies and build output are left out."""
    names: List[str] = []
    if tree is None:
        for _, folders, files in os.walk(str(root / folder)):
            names += files
            folders[:] = [f for f in folders if _ours(f)]
        tree = {path for path in named if not (root / path).exists()}
    depth = len(folder.parts)
    for path in tree:
        parts = tuple(path.split("/"))
        if parts[:depth] == folder.parts and all(_ours(p) for p in parts[depth:-1]):
            names.append(parts[-1])
    return [e for e in (Path(n).suffix.lower() for n in names) if e in CODE]


def _ours(folder: str) -> bool:
    return not folder.startswith(".") and folder not in NOT_OURS


def member_for(root: Path, members: Dict[str, Any], role: str, names: List[str], path: str,
               named: Set[str], tree: Optional[Set[str]], read: Dict[Path, List[str]]) -> str:
    """Which of the role's members takes `path`.

    `named` are the paths asked about: they count as there although the disk may not have them yet.
    `tree` is every file of the branch looked at, and replaces the disk. `read` keeps each folder's
    code, so that many paths of one folder read it once.
    """
    general = _general_first(members, role, names)[0]
    here = Path(path)
    is_folder = path == "." or (tree is None and (root / here).is_dir())

    def code_in(folder: Path) -> List[str]:
        if folder not in read:
            read[folder] = _code_in(root, folder, named, tree)
        return read[folder]

    def has(folder: Path, files: Any) -> bool:
        if tree is not None:
            return any((folder / f).as_posix() in tree for f in files)
        return any((folder / f).as_posix() in named or (root / folder / f).is_file() for f in files)

    endings = code_in(here) if is_folder else [e for e in [here.suffix.lower()] if e in CODE]
    for folder in ([here] if is_folder else []) + (list(here.parents) if path != "." else []):
        for name in names:
            info = members["plugins"].get(name, {})
            if specialty(members, role, name) == GENERAL or not has(folder, info.get("files", [])):
                continue
            both = has(folder, PROJECT_FILES)  # two kinds of project in one folder: its code says which it is
            judged = endings or (code_in(folder) if both else [])
            code = info.get("code") or list(CODE)
            its_own = folder == here and not both
            if its_own or 2 * sum(e in code for e in judged) >= len(judged):  # half of it, or no code at all
                return name
        if has(folder, PROJECT_FILES):
            break
    return general


def who(root: Path, members: Dict[str, Any], config: Config, role: str, step: str,
        paths: List[str], trees: Optional[Tuple[Set[str], Set[str]]] = None) -> List[Tuple[str, str, List[str]]]:
    """[(command, member, its paths)] for `step` on `paths`, the general member first. Empty when no member does it.

    `trees`: the files of the branch the paths come from, which may not be the one checked out, and
    those of the commit it left its base at: a path the branch deletes is judged where it was."""
    names = effective(members, config)[role]
    doing = [n for n in _general_first(members, role, names) if step in steps_of(members, role, n)]
    if not doing:
        return []
    if step in members["roles"][role].get("whole_change", []):
        return [(steps_of(members, role, doing[0])[step], doing[0], [])]
    taken: Dict[str, List[str]] = {}
    named = set(paths)
    read: List[Dict[Path, List[str]]] = [{}, {}]  # the folders read so far, in the branch and where it left its base
    for path in paths:
        old = trees is not None and path not in trees[0]
        tree = None if trees is None else trees[old]
        taken.setdefault(member_for(root, members, role, doing, path, named, tree, read[old]), []).append(path)
    return [(steps_of(members, role, n)[step], n, taken[n]) for n in doing if n in taken]


def _member_text(members: Dict[str, Any], role: str, plugin: str, brief: bool = False) -> str:
    moves = plugin == members["roles"][role]["default"] or members["plugins"][plugin]["moves_cards"]
    moved = "moves its cards" if moves else "moves no cards"
    if brief:  # the table above it already names the commands
        return "%s (%s)" % (plugin, moved)
    steps = ", ".join("%s: %s" % (s, c) for s, c in steps_of(members, role, plugin).items())
    return "%s (%s; %s)" % (plugin, steps, moved)


def roster_line(root: Path, members: Optional[Dict[str, Any]] = None, brief: bool = False) -> Optional[str]:
    """The session-start line naming every role that differs from the default crew, or None for that crew.

    `brief`: the note under `show`'s table instead: one role a line, without the commands the table names."""
    crew, config, error = read_crew(root)
    if error:
        line = "crew roster: %s, so the default crew applies. Tell the Captain; /crew:roster shows it." % error
        return " ".join(line.encode("ascii", "replace").decode("ascii").split())
    members = members or load_members()
    parts: List[str] = []
    unknown = 0
    for role, value in config.items():
        if role not in members["roles"]:
            unknown += 1
            continue
        chosen, usual = _chosen(members, role, value), defaults(members, role)
        if chosen is None:
            names = [value] if isinstance(value, str) else value
            why = "but a role takes one member" if len(names) > 1 and all(fills(members, role, n) for n in names) \
                else "which can't fill it"
            parts.append("%s names %s, %s, so its default %s %s"
                         % (role, " and ".join(shown(n) for n in names[:SHOWN_PATHS]) or "no member", why,
                            " and ".join(usual), "applies" if len(usual) == 1 else "apply"))
        elif not chosen:
            parts.append("%s is off" % role)
        elif chosen != usual:
            parts.append("%s is %s" % (role, " and ".join(_member_text(members, role, n, brief) for n in chosen)))
    if unknown:
        parts.append("%d %s no crew role and %s ignored" % (unknown, "entry names" if unknown == 1 else "entries name",
                                                          "is" if unknown == 1 else "are"))
    if not parts:
        return None
    if brief:
        return "\n".join(["Changed from the default crew (.claude/crew.json):"] + ["- %s" % p for p in parts]) \
            .encode("ascii", "replace").decode("ascii")
    line = ("crew roster (.claude/crew.json): %s%s. Follow the crew-workflow skill's Roster section for these roles."
            % ("" if crew == DEFAULT_CREW else "the %s crew: " % crew, "; ".join(parts)))
    return line.encode("ascii", "replace").decode("ascii")


def _with(members: Dict[str, Any], config: Config, role: str, names: List[str]) -> Config:
    """The config with these members on the role, in its shortest form: the default ones need no entry."""
    out = {r: v for r, v in config.items() if r != role}
    names = _general_first(members, role, names)
    if sorted(names) == sorted(defaults(members, role)):
        return out
    if not names:
        out[role] = OFF
    elif len(names) == 1 and names[0] != members["roles"][role]["default"]:
        out[role] = names[0]
    else:
        out[role] = names
    return out


def with_member(members: Dict[str, Any], config: Config, role: str, plugin: str) -> Config:
    """The config with `plugin` as the role's one member, in place of the one there."""
    if effective(members, config)[role] == [plugin] and (role not in config or
                                                         _chosen(members, role, config[role]) is not None):
        return dict(config)
    return _with(members, config, role, [plugin])


def own_roles(members: Dict[str, Any], config: Config, crew: str) -> Config:
    """What the file itself has to say for this config: only what the crew does not give already."""
    base = load_crews()[crew]
    out = {role: value for role, value in config.items() if role not in base or value != base[role]}
    out.update({role: members["roles"][role]["default"] for role in base if role not in config})
    return out


def write_config(root: Path, config: Config, members: Dict[str, Any], crew: str = DEFAULT_CREW) -> None:
    order = list(members["roles"])
    config = own_roles(members, config, crew)
    roles = {r: config[r] for r in sorted(config, key=lambda r: (order.index(r) if r in order else len(order), r))}
    main = main_root(root)
    path = main / CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".crew.", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        named = {} if crew == DEFAULT_CREW else {"crew": crew}
        f.write(json.dumps({**named, "roles": roles}, indent=2) + "\n")
    os.replace(tmp, path)
    keep_out_of_git(main)


def changed_roles(members: Dict[str, Any], config: Config, crew: str) -> List[str]:
    """The roles whose members are not the ones the crew gives them."""
    now, usual = effective(members, config), effective(members, load_crews()[crew])
    return [role for role in now if now[role] != usual[role]]


def not_installed(plugins: List[str]) -> Optional[List[str]]:
    """Which of the plugins are not beside this one, or None when this is no folder of plugins."""
    here = Path(__file__).resolve().parents[3]
    if here.name not in ("crew", "_shared"):  # a marketplace's cache keeps each version in a folder of its own
        return None
    return [name for name in plugins if not any(
        (here.parent / name / f).is_file() for f in ("plugin.json", ".claude-plugin/plugin.json"))]


def _use(root: Path, members: Dict[str, Any], crew: str) -> int:
    crews = load_crews()
    if crew not in crews:
        print("no crew %r (crews: %s); nothing was changed" % (crew, ", ".join(crews)), file=sys.stderr)
        return 1
    error = _read_file(root)[2]
    if error:
        print("%s; fix or delete it, nothing was changed" % error, file=sys.stderr)
        return 2
    now, config, unknown = read_crew(root)
    dropped = [] if unknown else changed_roles(members, config, now)
    if now == crew and not unknown and not own_roles(members, config, crew):
        print("This repository already uses the %s crew; nothing changed." % crew)
    else:
        write_config(root, crews[crew], members, crew)
        print("This repository now uses the %s crew (%s)." % (crew, CONFIG.as_posix()))
        if dropped:
            print("Its roles are the crew's own, no longer changed here: %s." % ", ".join(dropped))
    needed = [name for names in effective(members, crews[crew]).values() for name in names]
    missing = not_installed(needed)
    if missing is None:
        print("Check that these plugins are installed: %s." % ", ".join(needed))
    elif missing:
        print("Not installed: %s. From the plugins repository: %s; then /reload-plugins."
              % (", ".join(missing), " and ".join(
                  "python -m tools.apkit install %s --target claude-code" % name for name in missing)))
    return 0


def _commands(commands: List[str]) -> str:
    """A member's commands in a few characters: `/<plugin>:* (N)` when they share one plugin."""
    if not commands:
        return "skipped"
    plugins = {m.group(1) for m in (re.match(r"/([\w-]+):", c) for c in commands) if m}
    if len(plugins) == 1 and all(c.startswith("/") for c in commands):
        return "/%s:* (%d)" % (plugins.pop(), len(commands))
    return "%d commands" % len(commands)


def show(members: Dict[str, Any], config: Config, crew: str = DEFAULT_CREW, brief: bool = False) -> str:
    """The crew as one plain-text table, its columns lined up with spaces, so it reads the same however it is
    shown. A row per command (`brief`: a row per member, its commands counted); a role that is off is one row."""
    changed = changed_roles(members, config, crew)
    groups: List[List[List[str]]] = []
    for role, plugins in effective(members, config).items():
        for plugin in plugins:
            commands = list(steps_of(members, role, plugin).values())
            first = [role, plugin, specialty(members, role, plugin)]
            if brief or not commands:
                groups.append([first + [_commands(commands)]])
            else:
                groups.append([(first if i == 0 else ["", "", ""]) + [c] for i, c in enumerate(commands)])
        if not plugins:
            groups.append([[role, OFF, "-", "skipped"]])
    header = ["Role", "Member", "Specialty", "Command"]
    widths = [max(len(row[i]) for row in [header] + [r for g in groups for r in g]) for i in range(4)]

    def line(cells: List[str]) -> str:
        return "  ".join(cell.ljust(width) for cell, width in zip(cells, widths)).rstrip()

    lines = ["Crew: %s%s" % (crew, ", changed here: %s" % ", ".join(changed) if changed else ""), "",
             line(header), line(["-" * w for w in widths])]
    for i, group in enumerate(groups):
        if i and not brief:
            lines.append("")
        lines += [line(row) for row in group]
    return "\n".join(lines)


def _git_files(root: Path, *args: str) -> Optional[List[str]]:
    result = subprocess.run(["git", *args], cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            check=False)
    if result.returncode != 0:
        return None
    return [p for p in result.stdout.decode("utf-8", "replace").split("\0") if p]


def changed_files(root: Path, base: str, head: str) -> Optional[Tuple[List[str], Tuple[Set[str], Set[str]]]]:
    """(the files that differ between `head` and where it left `base`, every file of both commits), or
    None when git can't say."""
    if base.startswith("-") or head.startswith("-"):  # a ref never does: git would read it as an option
        return None
    changed = _git_files(root, "diff", "--name-only", "--no-renames", "-z", "%s...%s" % (base, head), "--")
    left = subprocess.run(["git", "merge-base", base, head], cwd=str(root), stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, check=False).stdout.decode("ascii", "replace").strip()
    new, old = (_git_files(root, "ls-tree", "-r", "--name-only", "-z", ref) if ref else None for ref in (head, left))
    return None if changed is None or new is None or old is None else (changed, (set(new), set(old)))


def relative(root: Path, path: str) -> Optional[str]:
    """`path` from the repository's root, or None when it is outside."""
    given = os.path.normpath(os.path.join(str(root), path))
    tries = [given]
    if os.path.isabs(path):  # the root is resolved: a path through a symlink to it is inside too
        tries.append(os.path.join(os.path.realpath(os.path.dirname(given)), os.path.basename(given)))
        tries.append(os.path.realpath(given))  # the path may be that symlink
    for full in tries:
        try:
            rel = os.path.relpath(full, str(root)).replace(os.sep, "/")
        except ValueError:  # another drive, on Windows
            continue
        if rel != ".." and not rel.startswith("../"):
            return rel
    return None


def _printable(path: str) -> str:
    return "".join(c if c.isprintable() else "?" for c in path)


def _for(args: argparse.Namespace, root: Path, members: Dict[str, Any], config: Config) -> int:
    if args.role not in members["roles"]:
        print("no crew role %r (one of: %s)" % (args.role, ", ".join(members["roles"])), file=sys.stderr)
        return 1
    steps = members["roles"][args.role]["steps"]
    if args.step not in steps:
        print("no step %r for %s (one of: %s)" % (args.step, args.role, ", ".join(steps)), file=sys.stderr)
        return 1
    trees: Optional[Tuple[Set[str], Set[str]]] = None
    if args.changed:
        found_files = changed_files(root, args.changed, args.head)
        if found_files is None:
            print("git could not compare %s and %s" % (args.changed, args.head), file=sys.stderr)
            return 2
        paths, trees = found_files
        if not paths:
            print("no files changed since %s" % args.changed)
            return 0
    else:
        paths = []
        for given in args.paths or ["."]:
            path = relative(root, given)
            if path is None:
                print("%s is outside the repository" % given, file=sys.stderr)
                return 1
            paths.append(path)
    if not effective(members, config)[args.role]:
        print("%s is off for this repository: skip the step (see the crew-workflow skill's Roster section)" % args.role)
        return 0
    found = who(root, members, config, args.role, args.step, paths, trees)
    if not found:
        print("no %s on this crew does %s: skip the step" % (args.role, args.step))
    for command, plugin, taken in found:
        more = len(taken) - SHOWN_PATHS
        where = ", ".join(_printable(p) for p in taken[:SHOWN_PATHS]) + (" and %d more" % more if more > 0 else "")
        print("%s - %s (%s): %s" % (command, plugin, specialty(members, args.role, plugin),
                                    where or "the whole change"))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a path may hold what the console's code page can't
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("show", "use", "for", "add", "remove"):
        p = sub.add_parser(name)
        if name == "add":
            p.add_argument("plugin")
            p.add_argument("--role")
        elif name == "show":
            p.add_argument("--brief", action="store_true", help="one row per member, its commands counted")
        elif name == "use":
            p.add_argument("crew", help="one of the crews in crews.json")
        elif name == "remove":
            p.add_argument("target", metavar="role|plugin")
        elif name == "for":
            p.add_argument("paths", nargs="*", help="files or folders, from the repository's root (default: the root)")
            p.add_argument("--changed", metavar="BASE", help="the files changed since BASE, instead of paths")
            p.add_argument("--head", default="HEAD", help="the branch --changed looks at (default: HEAD)")
            p.add_argument("--role", required=True)
            p.add_argument("--step", required=True)
        p.add_argument("--repo", type=Path, help="the repository (default: the one the current folder is in)")
    args = parser.parse_args(argv)
    if args.cmd == "for" and args.changed and args.paths:
        parser.error("give paths or --changed, not both")

    root = find_root(args.repo) if args.repo else find_root()
    if root is None:
        print("not in a repository: the roster is kept in its .claude/crew.json", file=sys.stderr)
        return 2
    members = load_members()
    if args.cmd == "use":
        return _use(root, members, args.crew)
    crew, config, error = read_crew(root)
    if error and args.cmd == "for":
        print("%s, so the default crew applies" % error, file=sys.stderr)
    elif error:
        print("%s; fix or delete it, nothing was changed" % error, file=sys.stderr)
        return 2

    if args.cmd == "for":
        return _for(args, root, members, config)

    if args.cmd == "show":
        print(show(members, config, crew, args.brief))
        note = roster_line(root, members, brief=True)
        if note:
            print("\n" + note)
        committed = committed_note(root)
        if committed:
            print("\n" + committed)
        return 0

    default_of = {info["default"]: role for role, info in members["roles"].items()}
    if args.cmd == "remove":
        target = args.target
        if target in members["roles"]:
            write_config(root, _with(members, config, target, []), members, crew)
            print("%s is off for this repository (%s). Its steps are skipped; see the crew-workflow skill's "
                  "Roster section." % (target, CONFIG.as_posix()))
            return 0
        role = members["plugins"].get(target, {}).get("role")
        if role is None:
            print("no crew role or member %r (roles: %s)" % (target, ", ".join(members["roles"])), file=sys.stderr)
            return 1
        now = effective(members, config)[role]
        if target not in now:
            print("%s is not on this crew" % target, file=sys.stderr)
            return 1
        left = [n for n in now if n != target]
        write_config(root, _with(members, config, role, left), members, crew)
        print("%s is off this repository's crew; %s (%s)."
              % (target, "the %s role keeps %s" % (role, " and ".join(left)) if left
                 else "the %s role has no member left, so it is off" % role, CONFIG.as_posix()))
        return 0

    plugin = args.plugin
    role = default_of.get(plugin) or members["plugins"].get(plugin, {}).get("role")
    if role is None:
        print("%s declares no crew role, so it can't join the crew (crew members: %s)"
              % (plugin, ", ".join(list(default_of) + list(members["plugins"]))), file=sys.stderr)
        return 1
    if args.role and args.role != role:
        print("%s fills %s, not %s" % (plugin, role, args.role), file=sys.stderr)
        return 1
    before = effective(members, config)[role]
    changed = with_member(members, config, role, plugin)
    if changed == config:
        print("%s is already on this repository's crew; nothing changed." % plugin)
        return 0
    write_config(root, changed, members, crew)
    print("The %s role of this repository is now %s (%s)."
          % (role, " and ".join("%s, %s" % (n, specialty(members, role, n))
                                for n in effective(members, changed)[role]), CONFIG.as_posix()))
    gone = [n for n in before if n != plugin]
    if gone:
        print("A crew role has one member: %s replaces %s." % (plugin, " and ".join(gone)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
