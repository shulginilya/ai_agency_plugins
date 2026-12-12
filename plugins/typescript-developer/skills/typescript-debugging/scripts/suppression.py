#!/usr/bin/env python3
"""Find the TypeScript and JavaScript patterns that hide a symptom instead of fixing it.

Usage:
    python scripts/suppression.py src/cart.ts src/checkout.tsx
    python scripts/suppression.py --json src/cart.ts

This is the one home for the patterns: the plugin's PostToolUse hook imports
`added` from here, so the hook and the skill's advice can't drift apart.

Each pattern is narrow on purpose. A check that fires on ordinary code gets
ignored, and the point is that someone reads it the one time it fires.

Exits 0 whether or not anything was found: it reports, it doesn't gate.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Tuple

CODE_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts"}

PATTERNS: List[Tuple["re.Pattern[str]", str]] = [
    (
        re.compile(r"\bas\s+any\b|:\s*any\b(?!\s*:)|[<,]\s*any\s*(?=[>,\[])|\bas\s+unknown\s+as\b"),
        "an `any` (or `as unknown as`) that hides the value's real type",
    ),
    (
        re.compile(r"@ts-ignore|@ts-nocheck|@ts-expect-error"),
        "a `@ts-` directive that silences the compiler",
    ),
    (
        re.compile(r"eslint-disable|biome-ignore|oxlint-disable"),
        "a disabled lint rule",
    ),
    (
        re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}"),
        "an empty catch block: the failure is swallowed, not handled",
    ),
    (
        re.compile(r"\.catch\(\s*(?:\(\s*[^)]*\)|\w+)\s*=>\s*(?:\{\s*\}|undefined|null|void\s+0)\s*\)"),
        "a rejection handler that does nothing",
    ),
    (
        re.compile(r"(?<![\w$.])(?:it|test|describe)\.(?:skip|only)\(|(?<![\w$.])(?:x(?:it|test|describe)|f(?:it|describe))\("),
        "a skipped or focused test: if it caught the bug, skipping it is not the fix",
    ),
    (
        re.compile(
            # `x!.y`, `f(x!)`, `[x!, y]`, `x! as T`, `x!` then a chained call on the next line
            r"(?m)(?<=[\w)\]])!(?=[.\[)\];,]|\s+as\b|[ \t\r]*\n\s*[.?)\],;])"
            # `return x!` or `= x!` at the end of a line (code without semicolons); a comment or JSX
            # text that ends in `!` has neither, so it isn't flagged
            r"|(?:\breturn|[^=!<>]=)[ \t]*[\w$.\[\]()]*[\w)\]]![ \t\r]*$"
        ),
        "a non-null assertion (`!`) that tells the compiler a value can't be missing",
    ),
    (
        re.compile(r"\bsuppressHydrationWarning\b"),
        "`suppressHydrationWarning`, which hides a server and client render that differ",
    ),
]


def counts(text: str) -> Dict[str, int]:
    """How many times each pattern occurs in text, by label."""
    return {label: len(pattern.findall(text)) for pattern, label in PATTERNS}


def scan(text: str) -> List[str]:
    """The labels of every pattern present in text."""
    return [label for label, n in counts(text).items() if n]


def added(before: str, after: str) -> List[str]:
    """The labels whose count grew from before to after: what an edit added."""
    old = counts(before)
    return [label for label, n in counts(after).items() if n > old[label]]


def is_code(path: Path) -> bool:
    return path.suffix in CODE_SUFFIXES


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", help="files to check")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    findings = []
    for raw in args.paths:
        path = Path(raw)
        if not path.is_file() or not is_code(path):
            continue
        try:
            hits = scan(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if hits:
            findings.append({"path": str(path), "found": hits})

    if args.json:
        print(json.dumps(findings, indent=2))
        return 0
    for finding in findings:
        print("%s: %s" % (finding["path"], "; ".join(finding["found"])))
    if not findings:
        print("no symptom suppression found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
