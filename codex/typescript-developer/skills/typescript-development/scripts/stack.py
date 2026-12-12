#!/usr/bin/env python3
"""Say what a Node.js project uses and how to check it, before building in it.

    python stack.py                 # the project in the current folder
    python stack.py --dir apps/web  # another package, e.g. one in a workspace
    python stack.py --json          # the same facts as JSON

It reads the nearest package.json only (no network, nothing installed) and
reports:

* the package manager: the nearest `packageManager` field (the package's, else
  a workspace root's), else the lockfile found in the package's folder or a
  parent up to the repository root, else npm. Outside a git repository only
  the package's own folder is searched;
* the Node.js version the project declares: `engines.node`, else `.nvmrc`,
  else `.node-version`;
* the TypeScript and React versions from dependencies, devDependencies or
  peerDependencies of the package or, failing that, a workspace root (for
  TypeScript only when tsc finds a tsconfig.json for the package), or "not used";
* the commands to check it: typecheck, lint, test and build, each from the
  package's own scripts through its package manager. With no typecheck script
  and TypeScript in use with a tsconfig.json (the package's, or a parent's up
  to the repository root, as tsc finds it), a local `tsc --noEmit` (`tsc -b`
  when tsconfig.json only references other projects); npm's placeholder test
  script is skipped; a missing script is reported, never invented;
* Next.js: its version, the router the app uses (`app/`, `pages/` or both,
  also under `src/`) and its config file; Vercel: what shows it deploys there
  (`vercel.json`, `vercel.ts` and its .mts/.mjs/.js/.cjs forms, or a linked
  `.vercel/project.json` in the package
  or its workspace root, or a `vercel` dependency); eve: its version and each
  agent folder (`agent/` holding its instructions, agent files flat in the
  package, or `agents/<name>/`, as eve discovers them);
* the install command when node_modules is missing;
* which of the skill's references apply (`references`).

Standard library only; Python 3.9+.
Exit status: 0 reported, 2 no Node.js project here or a package.json that can't be read.
"""

from __future__ import annotations

import argparse
import fnmatch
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
NEXT_CONFIGS = ("next.config.ts", "next.config.mts", "next.config.mjs", "next.config.js", "next.config.cjs")
VERCEL_FILES = ("vercel.json", "vercel.ts", "vercel.mts", "vercel.mjs", "vercel.js", "vercel.cjs",
                ".vercel/project.json")
EVE_INSTRUCTIONS = ("instructions.md", "instructions.ts", "instructions")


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
    """The folder and its parents up to the repository root (a folder holding .git).

    Outside a repository, the folder alone: files in a home folder or above say nothing about this project.
    """
    folders = []
    directory = start
    while True:
        folders.append(directory)
        if (directory / ".git").exists():
            return folders
        if directory.parent == directory:
            return [start]
        directory = directory.parent


def parent_manifests(directory: Path) -> List[Dict[str, Any]]:
    """The package.json of each parent folder up to the repository root, nearest first; unreadable ones skipped."""
    found = []
    for folder in upward(directory)[1:]:
        try:
            found.append(read_manifest(folder))
        except StackError:
            continue
    return found


def posix_rel(path: Path, start: Path) -> str:
    return Path(os.path.relpath(path, start)).as_posix()


def workspace_patterns(folder: Path, manifest: Dict[str, Any]) -> List[str]:
    """The workspace globs a folder declares: package.json `workspaces` (a list, or {packages: [...]}),
    or pnpm-workspace.yaml's `packages:` list."""
    field = manifest.get("workspaces")
    if isinstance(field, dict):
        field = field.get("packages")
    patterns = [p for p in field if isinstance(p, str)] if isinstance(field, list) else []
    pnpm = folder / "pnpm-workspace.yaml"
    if pnpm.is_file():
        try:
            lines = pnpm.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, ValueError):
            lines = []
        in_packages = False
        flow: Optional[str] = None  # a flow list still open across lines
        for line in lines:
            text = line.strip()
            if flow is not None:
                text = strip_comment(text)
                flow += " " + text
                if "]" in text:
                    patterns += flow_items(flow)
                    flow = None
                continue
            if not text or text.startswith("#"):
                continue
            if text.startswith("-"):  # a list item, indented or at column 0
                if in_packages:
                    patterns.append(yaml_scalar(text[1:]))
            elif not line[0].isspace():  # a top-level key ends the previous list
                key, _, rest = text.partition(":")
                in_packages = key.strip() == "packages"
                rest = strip_comment(rest.strip())
                if in_packages and rest.startswith("["):  # flow form: packages: [a, b]
                    if "]" in rest:
                        patterns += flow_items(rest)
                    else:
                        flow = rest
    return [p for p in patterns if p]


def strip_comment(text: str) -> str:
    """The line without its YAML comment: a # at the start or after whitespace, outside quotes."""
    quote = ""
    for index, char in enumerate(text):
        if quote:
            if char == quote:
                quote = ""
        elif char in ("'", '"'):
            quote = char
        elif char == "#" and (index == 0 or text[index - 1].isspace()):
            return text[:index].rstrip()
    return text


def flow_items(text: str) -> List[str]:
    """The items of a YAML flow list, `[a, 'b']`, which may have spanned lines."""
    inner = text.strip()[1:].split("]")[0]
    return [yaml_scalar(item) for item in inner.split(",") if item.strip()]


def yaml_scalar(text: str) -> str:
    """A one-line YAML scalar: the text inside its quotes, or the plain text before a ` #` comment."""
    text = text.strip()
    if text[:1] in ("'", '"'):
        end = text.find(text[0], 1)
        return text[1:end] if end > 0 else text[1:]
    for index, char in enumerate(text):  # a comment starts at # after whitespace
        if char == "#" and index > 0 and text[index - 1].isspace():
            return text[:index].strip()
    return text


def glob_segments(parts: List[str], patterns: List[str]) -> bool:
    """Workspace globs: each `*` stays inside one folder name; `**` spans any number of folders."""
    if not patterns:
        return not parts
    if patterns[0] == "**":
        return any(glob_segments(parts[i:], patterns[1:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], patterns[0]) and \
        glob_segments(parts[1:], patterns[1:])


def workspace_match(member: str, pattern: str) -> bool:
    pattern = pattern.strip()
    while pattern.startswith("./"):
        pattern = pattern[2:]
    pattern = pattern.rstrip("/") or "."
    return glob_segments(member.split("/"), pattern.split("/"))


def workspace_root(directory: Path) -> Optional[Tuple[Path, Dict[str, Any]]]:
    """The nearest parent folder, up to the repository root, whose workspaces list this package."""
    for folder in upward(directory)[1:]:
        try:
            manifest = read_manifest(folder)
        except StackError:
            manifest = {}
        patterns = workspace_patterns(folder, manifest)
        if not patterns:
            continue
        member = posix_rel(directory, folder)
        if any(workspace_match(member, p) for p in patterns if not p.startswith("!")) and \
                not any(workspace_match(member, p[1:]) for p in patterns if p.startswith("!")):
            return folder, manifest
    return None


def nearest_tsconfig(directory: Path) -> Optional[Path]:
    """The folder of the tsconfig.json tsc uses without -p: this folder's, else the nearest parent's."""
    return next((folder for folder in upward(directory) if (folder / "tsconfig.json").is_file()), None)


def package_manager(directory: Path, manifests: List[Dict[str, Any]]) -> Tuple[str, Optional[Path]]:
    """(the manager, the lockfile path or None). The nearest `packageManager` field wins over a lockfile."""
    declared = next((str(m["packageManager"]).split("@")[0] for m in manifests if m.get("packageManager")), "")
    for folder in upward(directory):
        for lockfile, manager in LOCKFILES:
            if (folder / lockfile).is_file():
                return (declared if declared in RUN else manager), folder / lockfile
    return (declared if declared in RUN else "npm"), None


def version_file(path: Path) -> Optional[List[str]]:
    """The lines of an .nvmrc or .node-version: UTF-8, or UTF-16 with a BOM (PowerShell 5.1's `echo 20 > .nvmrc`)."""
    try:
        data = path.read_bytes()
        text = data.decode("utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else data.decode("utf-8-sig")
    except (OSError, ValueError):
        return None
    return text.strip().splitlines()


def node_version(directory: Path, manifest: Dict[str, Any], notes: List[str]) -> Dict[str, Optional[str]]:
    engines = manifest.get("engines")
    if isinstance(engines, dict) and isinstance(engines.get("node"), str) and engines["node"].strip():
        return {"version": engines["node"].strip(), "source": "engines.node"}
    for name in NODE_FILES:
        for folder in upward(directory):
            path = folder / name
            if path.is_file():
                value = version_file(path)
                if value is None:
                    notes.append("%s can't be read as text; it was skipped" % posix_rel(path, directory))
                    continue
                if value and value[0].strip():
                    source = name if folder == directory else posix_rel(path, directory)
                    return {"version": value[0].strip(), "source": source}
    return {"version": None, "source": None}


def dependency(manifests: List[Dict[str, Any]], name: str) -> Optional[str]:
    """The version of the first manifest that declares it: the package's own, then a workspace root's."""
    for manifest in manifests:
        for key in DEP_KEYS:
            deps = manifest.get(key)
            if isinstance(deps, dict) and isinstance(deps.get(name), str):
                return deps[name]
    return None


def skip_blank(text: str, j: int) -> int:
    """The index of the next character from j that is not whitespace or inside a comment."""
    n = len(text)
    while j < n:
        if text[j] in " \t\r\n":
            j += 1
        elif text.startswith("//", j):
            end = text.find("\n", j)
            j = n if end < 0 else end
        elif text.startswith("/*", j):
            end = text.find("*/", j + 2)
            j = n if end < 0 else end + 2
        else:
            break
    return j


def parse_jsonc(text: str) -> Any:
    """JSON with comments and trailing commas, as tsconfig allows. Strings are left untouched."""
    out: List[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith(("//", "/*"), i):
            i = skip_blank(text, i)
        elif ch == ",":
            j = skip_blank(text, i + 1)
            if not (j < n and text[j] in "}]"):
                out.append(ch)
            i += 1
        else:
            out.append(ch)
            i += 1
    return json.loads("".join(out))


def solution_config(directory: Path) -> bool:
    """Whether tsconfig.json only references other projects (`"files": []` with `references`), as Vite's does.

    On such a config, `tsc --noEmit` has no input files and passes whatever the code holds.
    """
    try:
        config = parse_jsonc((directory / "tsconfig.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    if not isinstance(config, dict) or not config.get("references"):
        return False
    return config.get("files") == [] or (config.get("include") == [] and not config.get("files"))


def leading_major(version: str) -> Optional[int]:
    """The major version a range starts at: "^16.1.0" and ">=16" give 16; "latest" gives None."""
    digits = ""
    for char in version.lstrip("^~>=v <"):
        if not char.isdigit():
            break
        digits += char
    return int(digits) if digits else None


def nextjs(directory: Path, scoped: List[Dict[str, Any]]) -> Optional[Dict[str, Optional[str]]]:
    version = dependency(scoped, "next")
    if version is None:
        return None
    # Next.js ignores src/app and src/pages when app or pages exists at the root.
    routers = [name for name in ("app", "pages") if (directory / name).is_dir()] or \
        [name for name in ("app", "pages") if (directory / "src" / name).is_dir()]
    config = next((name for name in NEXT_CONFIGS if (directory / name).is_file()), None)
    return {"version": version, "router": "+".join(routers) or None, "config": config}


def vercel(directory: Path, root: Optional[Path], scoped: List[Dict[str, Any]]) -> Optional[List[str]]:
    found = [name for name in VERCEL_FILES if (directory / name).is_file()]
    if root is not None:
        found += ["%s (workspace root)" % name for name in VERCEL_FILES if (root / name).is_file()]
    if dependency(scoped, "vercel") is not None:
        found.append("vercel (dependency)")
    return found or None


def eve_agents(directory: Path, eve_declared: bool) -> List[str]:
    """Agent folders eve discovers, by its rules: a root `agent/` (which makes the project
    single-agent), else agent files flat in the app root (counted only with eve declared, since
    an instructions.md alone says little), else each `agents/<name>/` without a package.json of its
    own, holding its files in `agent/` or (with eve declared) flat."""
    def has_instructions(folder: Path) -> bool:
        return any((folder / name).exists() for name in EVE_INSTRUCTIONS)
    if has_instructions(directory / "agent"):
        return ["agent"]
    if eve_declared and has_instructions(directory):
        return ["."]
    members = directory / "agents"
    if not members.is_dir():
        return []
    found = []
    for child in sorted(members.iterdir()):
        if not child.is_dir() or (child / "package.json").is_file():
            continue
        if has_instructions(child / "agent"):
            found.append("agents/%s/agent" % child.name)
        elif eve_declared and has_instructions(child):  # flat, like the root's: only with eve
            found.append("agents/%s" % child.name)
    return found


def install_command(manager: str, lockfile: Optional[Path]) -> str:
    if lockfile is None:
        return "%s install" % manager  # a frozen install fails with no lockfile to freeze
    if manager == "pnpm":
        return "pnpm install --frozen-lockfile"
    if manager == "yarn":
        berry = (lockfile.parent / ".yarnrc.yml").is_file()
        return "yarn install --immutable" if berry else "yarn install --frozen-lockfile"
    if manager == "bun":
        return "bun install --frozen-lockfile"
    return "npm ci"


def stack(directory: Path) -> Dict[str, Any]:
    manifest = read_manifest(directory)  # before resolving, so an error names the folder as it was given
    directory = directory.resolve()
    scripts = manifest.get("scripts") if isinstance(manifest.get("scripts"), dict) else {}
    manifests = [manifest] + parent_manifests(directory)
    manager, lockfile = package_manager(directory, manifests)
    notes: List[str] = []
    # A parent counts only as a workspace root that lists this package: a repo's root project says nothing
    # about a separate package beside it.
    root = workspace_root(directory)
    scoped = [manifest] + ([root[1]] if root else [])
    # tsc without -p uses the nearest tsconfig.json. A parent's counts only when it is the workspace root's
    # and has input files of its own: a root solution config gives tsc nothing to check from this package.
    config_dir = nearest_tsconfig(directory)
    if config_dir == directory:
        has_tsconfig = True
    else:
        has_tsconfig = (config_dir is not None and root is not None and config_dir == root[0]
                        and not solution_config(config_dir))
        if config_dir is not None and not has_tsconfig:
            notes.append("the nearest tsconfig.json (%s) does not cover this package"
                         % posix_rel(config_dir / "tsconfig.json", directory))
    typescript = dependency(scoped if has_tsconfig else [manifest], "typescript")
    react = dependency(scoped, "react")
    if lockfile is None:
        notes.append("no lockfile found: installs are not reproducible; %s is assumed" % manager)
    if typescript is None and (directory / "tsconfig.json").is_file():
        notes.append("tsconfig.json exists but typescript is not in package.json")

    checks: Dict[str, Optional[str]] = {"typecheck": None, "lint": None, "test": None, "build": None}
    for name in TYPECHECK_SCRIPTS:
        if name in scripts:
            checks["typecheck"] = "%s %s" % (RUN[manager], name)
            break
    if checks["typecheck"] is None and typescript is not None and not has_tsconfig:
        notes.append("typescript is declared but there is no tsconfig.json for this package: no typecheck to run")
    elif checks["typecheck"] is None and typescript is not None:
        if solution_config(directory):
            checks["typecheck"] = "%s tsc -b" % LOCAL_BIN[manager]
            notes.append("no typecheck script, and tsconfig.json only references projects: tsc -b checks them "
                         "(it may write build output: check git status after)")
        else:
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

    next_facts = nextjs(directory, scoped)
    lint = scripts.get("lint")
    next_major = leading_major(next_facts["version"]) if next_facts else None
    if isinstance(lint, str) and "next lint" in lint and (next_major or 0) >= 16:
        notes.append("the lint script runs `next lint`, which Next.js 16 removed: run ESLint or Biome directly")
    vercel_facts = vercel(directory, root[0] if root else None, scoped)
    eve_version = dependency(scoped, "eve")
    agents = eve_agents(directory, eve_version is not None)
    eve_facts = {"version": eve_version, "agents": agents} if eve_version or agents else None
    if eve_version is None and agents:
        notes.append("eve agent files exist but eve is not in package.json")

    references = ["node.md"]
    if typescript is not None:
        references.append("typescript.md")
    if react is not None:
        references.append("react.md")
    for area, name in ((next_facts, "nextjs.md"), (vercel_facts, "vercel.md"), (eve_facts, "eve.md")):
        if area is not None:
            references.append(name)
    return {
        "dir": str(directory), "name": manifest.get("name"), "manager": manager,
        "lockfile": posix_rel(lockfile, directory) if lockfile else None,
        "node": node_version(directory, manifest, notes), "typescript": typescript, "react": react,
        "nextjs": next_facts, "vercel": vercel_facts, "eve": eve_facts,
        "install": install, "install_dir": install_dir, "checks": checks, "notes": notes,
        "references": references,
    }


def render_next(nextjs_facts: Optional[Dict[str, Optional[str]]]) -> str:
    if nextjs_facts is None:
        return "not used"
    router = "%s router" % nextjs_facts["router"] if nextjs_facts["router"] else "no app/ or pages/"
    return "%s (%s; %s)" % (nextjs_facts["version"], router, nextjs_facts["config"] or "no next.config")


def render_eve(eve_facts: Optional[Dict[str, Any]]) -> str:
    if eve_facts is None:
        return "not used"
    agents = "agents: %s" % ", ".join(eve_facts["agents"]) if eve_facts["agents"] else "no agent folder"
    return "%s (%s)" % (eve_facts["version"] or "not in package.json", agents)


def render(facts: Dict[str, Any]) -> str:
    lockfile = facts["lockfile"]
    node = facts["node"]
    lines = ["stack: %s%s" % (facts["dir"], " (%s)" % facts["name"] if facts["name"] else ""),
             "  package manager: %s (%s)" % (facts["manager"], lockfile or "no lockfile"),
             "  node: %s" % ("%s (%s)" % (node["version"], node["source"]) if node["version"] else "not declared"),
             "  typescript: %s" % (facts["typescript"] or "not used"),
             "  react: %s" % (facts["react"] or "not used"),
             "  next.js: %s" % render_next(facts["nextjs"]),
             "  vercel: %s" % (", ".join(facts["vercel"]) if facts["vercel"] else "not used"),
             "  eve: %s" % render_eve(facts["eve"]),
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
