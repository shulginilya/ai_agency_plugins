#!/usr/bin/env python3
"""Find every TypeScript or JavaScript file that uses a symbol, grouped by how it uses it.

Usage:
    python scripts/callers.py total
    python scripts/callers.py UserRepository --root apps/api --json

Kinds, strongest first; a file is listed under every strong kind it has, and
under "mentions" only when it has none:

    defines          function, class, const, let, var, interface, type or enum
    imports          a static import (also `import type`) or a require
    re-exports       export { x } from, export * as x from, and a barrel's
                     `export * from` of a file that defines or re-exports it
    dynamic imports  const { x } = await import(...), import(...).then(({ x }) ...)
    mentions         the name anywhere else: a call, a comment, a string, or
                     a local alias (`import { sum as x }` imports `sum`, not x)

`node_modules`, `.git`, `.next`, `.vercel` and `.turbo` are skipped
everywhere; build output (`dist`, `build`, `out`, `coverage`) only at the
root and next to a `package.json`. Search can't see a caller that
builds the name at runtime or one in another repository: say so in the report.

Exit 0 with a result (or "no callers found"), 2 for bad usage.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, List

SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"}
# skipped wherever they are
ALWAYS_SKIP = {"node_modules", ".git", ".next", ".vercel", ".turbo"}
# build output: skipped at the root and next to a package.json, where a package builds into them;
# a source folder that happens to be called build or out stays in
OUTPUT = {"dist", "build", "out", "coverage"}
KINDS = ("defines", "imports", "re-exports", "dynamic imports", "mentions")
SYMBOL = re.compile(r"^[A-Za-z_$][\w$]*$")

NAMED = r"\{(?P<named>[^{}]*)\}"
IMPORTS = [  # (pattern, how its braces name things)
    (re.compile(r"\bimport\s+(?:type\s+)?(?:(?P<default>[A-Za-z_$][\w$]*)\s*,?\s*)?"
                r"(?:%s|\*\s+as\s+(?P<ns>[A-Za-z_$][\w$]*))?\s*from\s*[\"']" % NAMED), "as"),
    (re.compile(r"\b(?:const|let|var)\s+(?:%s|(?P<default>[A-Za-z_$][\w$]*))\s*=\s*require\(" % NAMED), ":"),
]
REEXPORTS = [
    (re.compile(r"\bexport\s+(?:type\s+)?%s\s*from\b" % NAMED), "as"),
    (re.compile(r"\bexport\s+\*\s+as\s+(?P<ns>[A-Za-z_$][\w$]*)\s+from\b"), "as"),
]
DYNAMIC = [
    (re.compile(r"%s\s*=\s*(?:await\s+)?import\(" % NAMED), ":"),
    (re.compile(r"\bimport\([^)]*\)\s*\.then\(\s*\(?\s*%s" % NAMED), ":"),
]
LOCAL_EXPORT = re.compile(r"\bexport\s+(?:type\s+)?%s(?!\s*from\b)" % NAMED)
COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
STAR = re.compile(r"\bexport\s+\*\s+from\s*[\"'](?P<spec>\.[^\"']*)[\"']")


def imported(named: str, sep: str) -> List[str]:
    """The names a brace list takes from the module: `a as b` and `a: b` take `a`, never the local `b`."""
    names = []
    for item in COMMENT.sub("", named).split(","):
        item = re.sub(r"^\s*type\s+", "", item).strip()
        if not item or item.startswith("..."):
            continue
        item = item.split(sep, 1)[0] if sep == ":" else re.split(r"\s+as\s+", item, 1)[0]
        names.append(item.split("=", 1)[0].strip())
    return names


def uses(patterns, text: str, symbol: str):
    """The first match in text whose imported names (or default or namespace name) include symbol."""
    for pattern, sep in patterns:
        for match in pattern.finditer(text):
            groups = match.groupdict()
            if symbol in (groups.get("default"), groups.get("ns")):
                return match
            if groups.get("named") is not None and symbol in imported(groups["named"], sep):
                return match
    return None


def exports_as(text: str, symbol: str) -> bool:
    """Whether text exports symbol under that name: `export { total } from`, `export { x as total }`,
    or a local `export { total }` of something it imported."""
    for pattern in (REEXPORTS[0][0], LOCAL_EXPORT):
        for match in pattern.finditer(text):
            for item in COMMENT.sub("", match.group("named")).split(","):
                item = re.sub(r"^\s*type\s+", "", item).strip()
                if item and re.split(r"\s+as\s+", item)[-1].strip() == symbol:
                    return True
    return any(match.group("ns") == symbol for match in REEXPORTS[1][0].finditer(text))


def defines(symbol: str) -> "re.Pattern[str]":
    s = r"(?<![\w$])%s(?![\w$])" % re.escape(symbol)
    return re.compile(r"\b(?:function\*?|class|interface|type|enum)\s+%s"
                      r"|\b(?:const|let|var)\s+%s(?!\s*=\s*(?:require\(|(?:await\s+)?import\())" % (s, s))


def files(root: Path):
    for folder, dirs, names in os.walk(root):
        here = Path(folder)
        builds = here == root or (here / "package.json").is_file()
        dirs[:] = sorted(d for d in dirs if d not in ALWAYS_SKIP and not (builds and d in OUTPUT))
        for name in sorted(names):
            path = here / name
            if path.suffix in SUFFIXES:
                yield path


def resolve(importer: Path, spec: str):
    """The source file a relative specifier points at, trying TypeScript's extension rules."""
    base = importer.parent / spec
    stem, suffix = os.path.splitext(str(base))
    candidates = [str(base)] if suffix in SUFFIXES else []
    if suffix in (".js", ".jsx", ".mjs", ".cjs"):
        candidates += [stem + alt for alt in {".js": (".ts", ".tsx"), ".jsx": (".tsx",),
                                              ".mjs": (".mts",), ".cjs": (".cts",)}[suffix]]
    candidates += [str(base) + ext for ext in sorted(SUFFIXES)]
    candidates += [str(base / ("index" + ext)) for ext in sorted(SUFFIXES)]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return os.path.normcase(os.path.normpath(candidate))
    return None


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def find(symbol: str, root: Path) -> Dict[str, List[Dict]]:
    found: Dict[str, Dict[str, int]] = {kind: {} for kind in KINDS}
    mention = re.compile(r"(?<![\w$])%s(?![\w$])" % re.escape(symbol))
    definition = defines(symbol)
    stars = []  # (relative path, line, the file it re-exports everything from)
    passes_on = set()  # files that re-export the symbol under its own name
    for path in files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        for match in STAR.finditer(text):
            stars.append((rel, line_of(text, match.start()), resolve(path, match.group("spec"))))
        if not mention.search(text):
            continue
        strong = {
            "defines": definition.search(text),
            "imports": uses(IMPORTS, text, symbol),
            "re-exports": uses(REEXPORTS, text, symbol),
            "dynamic imports": uses(DYNAMIC, text, symbol),
        }
        for kind, match in strong.items():
            if match:
                found[kind][rel] = line_of(text, match.start())
        if exports_as(text, symbol):
            passes_on.add(rel)
        if not any(strong.values()):
            found["mentions"][rel] = line_of(text, mention.search(text).start())

    # `export * from "./cart"` re-exports the symbol without naming it; follow barrels of barrels,
    # starting from the files that define it and those that re-export it under its own name
    sources = {os.path.normcase(os.path.normpath(str(root / rel))) for rel in set(found["defines"]) | passes_on}
    changed = True
    while changed:
        changed = False
        for rel, line, target in stars:
            if target in sources and rel not in found["re-exports"]:
                found["re-exports"][rel] = line
                found["mentions"].pop(rel, None)
                sources.add(os.path.normcase(os.path.normpath(str(root / rel))))
                changed = True
    return {kind: [{"path": rel, "line": found[kind][rel]} for rel in sorted(found[kind])]
            for kind in KINDS if found[kind]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("symbol", help="the name to look for")
    parser.add_argument("--root", default=".", help="where to search (default: here)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    if not SYMBOL.match(args.symbol):
        print("callers: %r is not a JavaScript identifier" % args.symbol, file=sys.stderr)
        return 2
    root = Path(args.root)
    if not root.is_dir():
        print("callers: no folder %s" % root, file=sys.stderr)
        return 2

    found = find(args.symbol, root)
    if args.json:
        print(json.dumps({"symbol": args.symbol, "root": str(root), "files": found}, indent=2))
        return 0
    if not found:
        print("%s: no callers found under %s" % (args.symbol, root))
        return 0
    total = len({hit["path"] for hits in found.values() for hit in hits})
    print("%s: %d files" % (args.symbol, total))
    for kind, hits in found.items():
        print("  %s:" % kind)
        for hit in hits:
            print("    %s:%d" % (hit["path"], hit["line"]))
    print("Search can't see names built at runtime or callers in other repositories.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
