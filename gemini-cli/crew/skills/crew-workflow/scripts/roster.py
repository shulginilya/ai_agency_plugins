#!/usr/bin/env python3
"""This repository's crew: which plugin fills each crew role, or that the role is off.

    python roster.py show                      # the effective crew, as a table
    python roster.py add PLUGIN [--role ROLE]  # put a member on the crew (a role's default, or a replacement)
    python roster.py remove ROLE               # take a role off this repository's crew

The roster lives in the repository's checked-in .claude/crew.json:

    {"roles": {"designer": "off", "code-reviewer": "typescript-code-reviewer"}}

A role it does not name keeps its default member, so no file means the full
default crew. Which plugins can fill which role, and with which commands, is
members.json beside this script (compiled from each plugin's "crew"
declaration). Adding a role's default member back drops the role from the file.

Exit 0 done, 1 a request that names no crew member or role (nothing written),
2 not in a repository, or a .claude/crew.json that can't be read (never overwritten).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MEMBERS = Path(__file__).resolve().parent / "members.json"
CONFIG = Path(".claude") / "crew.json"
OFF = "off"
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


def read_config(root: Path) -> Tuple[Dict[str, str], Optional[str]]:
    """({role: plugin or "off"} as the file says, or {} and why it could not be read)."""
    path = root / CONFIG
    if not path.is_file():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        roles = data["roles"] if isinstance(data, dict) else None
        if not isinstance(roles, dict) or not all(isinstance(v, str) for v in roles.values()):
            raise ValueError('expected {"roles": {"<role>": "<plugin>" or "off"}}')
    except (OSError, ValueError, KeyError) as exc:
        return {}, "%s could not be read (%s)" % (CONFIG.as_posix(), str(exc).splitlines()[0][:120])
    return {str(k): v for k, v in roles.items()}, None


def _valid(members: Dict[str, Any], role: str, plugin: str) -> bool:
    if role not in members["roles"]:
        return False
    if plugin == OFF or plugin == members["roles"][role]["default"]:
        return True
    return members["plugins"].get(plugin, {}).get("role") == role


def effective(members: Dict[str, Any], config: Dict[str, str]) -> Dict[str, Optional[str]]:
    """{role: the plugin filling it, or None when it is off}, every role, in order."""
    out: Dict[str, Optional[str]] = {}
    for role, info in members["roles"].items():
        chosen = config.get(role)
        if chosen is None or not _valid(members, role, chosen):
            chosen = info["default"]
        out[role] = None if chosen == OFF else chosen
    return out


def steps_of(members: Dict[str, Any], role: str, plugin: Optional[str]) -> Dict[str, str]:
    if plugin is None:
        return {}
    if plugin == members["roles"][role]["default"]:
        return dict(members["roles"][role]["steps"])
    return dict(members["plugins"][plugin]["steps"])


def step_command(members: Dict[str, Any], config: Dict[str, str], role: str, step: str) -> Optional[str]:
    """The command that runs `step` of `role` on this crew, or None when no member does it."""
    return steps_of(members, role, effective(members, config).get(role)).get(step)


def roster_line(root: Path, members: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The session-start line naming every role that is off or replaced, or None for the default crew."""
    config, error = read_config(root)
    if error:
        line = "crew roster: %s, so the default crew applies. Tell the Captain; /crew:roster shows it." % error
        return " ".join(line.encode("ascii", "replace").decode("ascii").split())
    members = members or load_members()
    parts: List[str] = []
    unknown = 0
    for role, chosen in config.items():
        if role not in members["roles"]:
            unknown += 1
        elif not _valid(members, role, chosen):
            parts.append("%s names %s, which can't fill it, so its default %s applies"
                         % (role, shown(chosen), members["roles"][role]["default"]))
        elif chosen == OFF:
            parts.append("%s is off" % role)
        elif chosen != members["roles"][role]["default"]:
            info = members["plugins"][chosen]
            steps = ", ".join("%s: %s" % (s, c) for s, c in info["steps"].items())
            parts.append("%s is %s (%s; %s)" % (role, chosen, steps,
                                                "moves its cards" if info["moves_cards"] else "moves no cards"))
    if unknown:
        parts.append("%d %s no crew role and %s ignored" % (unknown, "entry names" if unknown == 1 else "entries name",
                                                          "is" if unknown == 1 else "are"))
    if not parts:
        return None
    line = ("crew roster (.claude/crew.json): %s. Follow the crew-workflow skill's Roster section for these roles."
            % "; ".join(parts))
    return line.encode("ascii", "replace").decode("ascii")


def write_config(root: Path, config: Dict[str, str], members: Dict[str, Any]) -> None:
    order = list(members["roles"])
    roles = {r: config[r] for r in sorted(config, key=lambda r: (order.index(r) if r in order else len(order), r))}
    path = root / CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".crew.", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps({"roles": roles}, indent=2) + "\n")
    os.replace(tmp, path)


def show(members: Dict[str, Any], config: Dict[str, str]) -> str:
    lines = ["| Role | Member | Steps |", "| --- | --- | --- |"]
    for role, plugin in effective(members, config).items():
        steps = steps_of(members, role, plugin)
        lines.append("| %s | %s | %s |" % (role, plugin or OFF, ", ".join(steps.values()) or "skipped"))
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("show", "add", "remove"):
        p = sub.add_parser(name)
        if name == "add":
            p.add_argument("plugin")
            p.add_argument("--role")
        elif name == "remove":
            p.add_argument("role")
        p.add_argument("--repo", type=Path, help="the repository (default: the one the current folder is in)")
    args = parser.parse_args(argv)

    root = find_root(args.repo) if args.repo else find_root()
    if root is None:
        print("not in a repository: the roster is kept in its .claude/crew.json", file=sys.stderr)
        return 2
    members = load_members()
    config, error = read_config(root)
    if error:
        print("%s; fix or delete it, nothing was changed" % error, file=sys.stderr)
        return 2

    if args.cmd == "show":
        print(show(members, config))
        note = roster_line(root, members)
        if note:
            print("\n" + note)
        return 0

    if args.cmd == "remove":
        if args.role not in members["roles"]:
            print("no crew role %r (one of: %s)" % (args.role, ", ".join(members["roles"])), file=sys.stderr)
            return 1
        config[args.role] = OFF
        write_config(root, config, members)
        print("%s is off for this repository (%s). Its steps are skipped; see the crew-workflow skill's "
              "Roster section." % (args.role, CONFIG.as_posix()))
        return 0

    plugin = args.plugin
    defaults = {info["default"]: role for role, info in members["roles"].items()}
    role = defaults.get(plugin) or members["plugins"].get(plugin, {}).get("role")
    if role is None:
        print("%s declares no crew role, so it can't join the crew (crew members: %s)"
              % (plugin, ", ".join(list(defaults) + list(members["plugins"]))), file=sys.stderr)
        return 1
    if args.role and args.role != role:
        print("%s fills %s, not %s" % (plugin, role, args.role), file=sys.stderr)
        return 1
    if plugin == members["roles"][role]["default"]:
        config.pop(role, None)
        what = "%s is back on the crew as the %s role's default member" % (plugin, role)
    else:
        config[role] = plugin
        what = "%s fills the %s role for this repository" % (plugin, role)
    write_config(root, config, members)
    print("%s (%s)." % (what, CONFIG.as_posix()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
