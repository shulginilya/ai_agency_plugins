#!/usr/bin/env python3
"""Say what a Node.js project uses and how to check it, before building in it.

    python stack.py                 # the project in the current folder
    python stack.py --dir apps/web  # another package, e.g. one in a workspace
    python stack.py --json          # the same facts as JSON

It reads the nearest package.json only (no network, nothing installed) and
reports:

* the package manager: the `packageManager` field, else the lockfile found in
  the package's folder or a parent up to the repository root, else npm;
* the Node.js version the project declares: `engines.node`, else `.nvmrc`,
  else `.node-version`;
* the TypeScript and React versions from dependencies, devDependencies or
  peerDependencies, or "not used";
* the commands to check it: typecheck, lint, test and build, each from the
  package's own scripts through its package manager. With no typecheck script
  and TypeScript in use, a local `tsc --noEmit`; npm's placeholder test
  script is skipped; a missing script is reported, never invented;
* the install command when node_modules is missing;
* which of the skill's references apply (`references`).

Standard library only; Python 3.9+.
Exit status: 0 reported, 2 no Node.js project here or a package.json that can't be read.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

LOCKFILES = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun"),
             ("package-lock.json", "npm"), ("npm-shrinkwrap.json", "npm"))
RUN = {"npm": "npm run", "pnpm": "pnpm run", "yarn": "yarn run", "bun": "bun run"}
# Each runs only a locally installed tsc: a bare `npx tsc` downloads the unrelated `tsc` package.
LOCAL_BIN = {"npm": "npx --no", "pnpm": "pnpm exec", "yarn": "yarn", "bun": "bun run"}
TYPECHECK_SCRIPTS = ("typecheck", "type-check", "check-types", "types", "tsc")
NPM_PLACEHOLDER_TEST = "no test specified"
DEP_KEYS = ("dependencies", "devDependencies", "peerDependencies")
NODE_FILES = (".nvmrc", ".node-version")


class StackError(Exception):
    pass


def read_manifest(directory: Path) -> Dict[str, Any]:
    path = directory / "package.json"
    if not path.is_file():
        raise StackError("no Node.js project in %s: there is no package.json" % directory)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise StackError("can't read %s: %s" % (path, exc)) from None
    if not isinstance(data, dict):
        raise StackError("%s is not a JSON object" % path)
    return data


def upward(start: Path) -> List[Path]:
    """The folder and its parents, up to the repository root (a folder holding .git) or the filesystem root."""
    folders = []
    directory = start
    while True:
        folders.append(directory)
        if (directory / ".git").exists() or directory.parent == directory:
            return folders
        directory = directory.parent


def posix_rel(path: Path, start: Path) -> str:
    return Path(os.path.relpath(path, start)).as_posix()


def package_manager(directory: Path, manifest: Dict[str, Any]) -> Tuple[str, Optional[Path]]:
    """(the manager, the lockfile path or None)."""
    declared = str(manifest.get("packageManager") or "").split("@")[0]
    for folder in upward(directory):
        for lockfile, manager in LOCKFILES:
            if (folder / lockfile).is_file():
                return (declared if declared in RUN else manager), folder / lockfile
    return (declared if declared in RUN else "npm"), None


def node_version(directory: Path, manifest: Dict[str, Any]) -> Dict[str, Optional[str]]:
    engines = manifest.get("engines")
    if isinstance(engines, dict) and isinstance(engines.get("node"), str) and engines["node"].strip():
        return {"version": engines["node"].strip(), "source": "engines.node"}
    for name in NODE_FILES:
        for folder in upward(directory):
            path = folder / name
            if path.is_file():
                try:
                    value = path.read_text(encoding="utf-8-sig").strip().splitlines()
                except OSError:
                    continue
                if value and value[0].strip():
                    source = name if folder == directory else posix_rel(path, directory)
                    return {"version": value[0].strip(), "source": source}
    return {"version": None, "source": None}


def dependency(manifest: Dict[str, Any], name: str) -> Optional[str]:
    for key in DEP_KEYS:
        deps = manifest.get(key)
        if isinstance(deps, dict) and isinstance(deps.get(name), str):
            return deps[name]
    return None


def install_command(manager: str, lockfile: Optional[Path]) -> str:
    if manager == "pnpm":
        return "pnpm install --frozen-lockfile"
    if manager == "yarn":
        berry = lockfile is not None and (lockfile.parent / ".yarnrc.yml").is_file()
        return "yarn install --immutable" if berry else "yarn install --frozen-lockfile"
    if manager == "bun":
        return "bun install --frozen-lockfile"
    return "npm ci" if lockfile is not None else "npm install"


def stack(directory: Path) -> Dict[str, Any]:
    manifest = read_manifest(directory)  # before resolving, so an error names the folder as it was given
    directory = directory.resolve()
    scripts = manifest.get("scripts") if isinstance(manifest.get("scripts"), dict) else {}
    manager, lockfile = package_manager(directory, manifest)
    typescript = dependency(manifest, "typescript")
    react = dependency(manifest, "react")
    notes: List[str] = []
    if lockfile is None:
        notes.append("no lockfile found: installs are not reproducible; %s is assumed" % manager)
    if typescript is None and (directory / "tsconfig.json").is_file():
        notes.append("tsconfig.json exists but typescript is not in package.json")

    checks: Dict[str, Optional[str]] = {"typecheck": None, "lint": None, "test": None, "build": None}
    for name in TYPECHECK_SCRIPTS:
        if name in scripts:
            checks["typecheck"] = "%s %s" % (RUN[manager], name)
            break
    if checks["typecheck"] is None and typescript is not None:
        checks["typecheck"] = "%s tsc --noEmit" % LOCAL_BIN[manager]
        notes.append("no typecheck script; a local tsc --noEmit is the fallback")
    if "lint" in scripts:
        checks["lint"] = "%s lint" % RUN[manager]
    if "test" in scripts:
        if NPM_PLACEHOLDER_TEST in str(scripts["test"]):
            notes.append("the test script is npm's placeholder: there are no tests to run")
        else:
            checks["test"] = "CI=true %s test" % RUN[manager]  # CI=true: test runners leave watch mode
    if "build" in scripts:
        checks["build"] = "%s build" % RUN[manager]

    installed = any((folder / "node_modules").is_dir() for folder in upward(directory))
    install = None if installed else install_command(manager, lockfile)
    install_dir = posix_rel(lockfile.parent, directory) if (install and lockfile) else "."

    references = ["node.md"]
    if typescript is not None:
        references.append("typescript.md")
    if react is not None:
        references.append("react.md")
    return {
        "dir": str(directory), "name": manifest.get("name"), "manager": manager,
        "lockfile": posix_rel(lockfile, directory) if lockfile else None,
        "node": node_version(directory, manifest), "typescript": typescript, "react": react,
        "install": install, "install_dir": install_dir, "checks": checks, "notes": notes,
        "references": references,
    }


def render(facts: Dict[str, Any]) -> str:
    lockfile = facts["lockfile"]
    node = facts["node"]
    lines = ["stack: %s%s" % (facts["dir"], " (%s)" % facts["name"] if facts["name"] else ""),
             "  package manager: %s (%s)" % (facts["manager"], lockfile or "no lockfile"),
             "  node: %s" % ("%s (%s)" % (node["version"], node["source"]) if node["version"] else "not declared"),
             "  typescript: %s" % (facts["typescript"] or "not used"),
             "  react: %s" % (facts["react"] or "not used"),
             "checks:"]
    if facts["install"]:
        where = "" if facts["install_dir"] == "." else "   (in %s)" % facts["install_dir"]
        lines.append("  install first: %s%s   node_modules is missing" % (facts["install"], where))
    for name, command in facts["checks"].items():
        lines.append("  %s: %s" % (name, command or "missing (no %s script)" % name))
    lines.append("references: %s" % ", ".join(facts["references"]))
    for note in facts["notes"]:
        lines.append("note: %s" % note)
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Say what a Node.js project uses and how to check it.")
    parser.add_argument("--dir", default=".", help="the package folder (default: the current folder)")
    parser.add_argument("--json", action="store_true", help="print the facts as JSON")
    args = parser.parse_args(argv)
    try:
        facts = stack(Path(args.dir))
    except StackError as exc:
        print("stack.py: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(facts, indent=2) if args.json else render(facts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
