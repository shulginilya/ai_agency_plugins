#!/usr/bin/env python3
"""Find every TypeScript or JavaScript file that uses a symbol, grouped by how it uses it.

Usage:
    python scripts/callers.py total
    python scripts/callers.py UserRepository --root apps/api --json

Kinds, strongest first; a file is listed under every strong kind it has, and
under "mentions" only when it has none:

    defines          function, class, const, let, var, interface, type or enum
    imports          a static import (also `import type`) or a require
    re-exports       export { x } from, export * as x from
    dynamic imports  const { x } = await import(...), import(...).then(({ x }) ...)
    mentions         the name anywhere else: a call, a comment, a string

`node_modules`, build output (`dist`, `build`, `out`, `.next`, `.vercel`,
`.turbo`, `coverage`) and `.git` are skipped. Search can't see a caller that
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
SKIP = {"node_modules", "dist", "build", "out", ".next", ".vercel", ".turbo", "coverage", ".git"}
KINDS = ("defines", "imports", "re-exports", "dynamic imports", "mentions")
SYMBOL = re.compile(r"^[A-Za-z_$][\w$]*$")


def patterns(symbol: str) -> Dict[str, "re.Pattern[str]"]:
    s = r"(?<![\w$])%s(?![\w$])" % re.escape(symbol)
    braces = r"\{[^{}]*%s[^{}]*\}" % s
    return {
        "defines": re.compile(
            r"\b(?:function\*?|class|const|let|var|interface|type|enum)\s+%s" % s),
        "imports": re.compile(
            r"\bimport\s+(?:type\s+)?(?:%s|%s|\*\s+as\s+%s|[\w$]+\s*,\s*%s)\s*from\b"
            r"|\b(?:const|let|var)\s+(?:%s|%s)\s*=\s*require\(" % (braces, s, s, braces, braces, s)),
        "re-exports": re.compile(
            r"\bexport\s+(?:type\s+)?%s\s*from\b|\bexport\s+\*\s+as\s+%s\s+from\b" % (braces, s)),
        "dynamic imports": re.compile(
            r"%s\s*=\s*(?:await\s+)?import\(|\bimport\([^)]*\)\s*\.then\(\s*\(?\s*%s" % (braces, braces)),
        "mentions": re.compile(s),
    }


def files(root: Path):
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for name in sorted(names):
            path = Path(folder) / name
            if path.suffix in SUFFIXES:
                yield path


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def find(symbol: str, root: Path) -> Dict[str, List[Dict]]:
    found: Dict[str, List[Dict]] = {}
    checks = patterns(symbol)
    for path in files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not checks["mentions"].search(text):
            continue
        rel = path.relative_to(root).as_posix()
        strong = False
        for kind in KINDS:
            if kind == "mentions" and strong:
                break
            match = checks[kind].search(text)
            if match:
                strong = strong or kind != "mentions"
                found.setdefault(kind, []).append({"path": rel, "line": line_of(text, match.start())})
    return {kind: found[kind] for kind in KINDS if kind in found}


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
