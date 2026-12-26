#!/usr/bin/env python3
"""callers.py: every file that imports, re-exports, dynamically imports or mentions a symbol."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
CALLERS = PLUGIN.parent / "_shared" / "skills" / "typescript-refactoring" / "scripts" / "callers.py"

FILES = {
    "src/cart.ts": "export function total(items: number[]) {\n  return items.reduce((a, b) => a + b, 0);\n}\n",
    "src/checkout.ts": "import { total } from \"./cart\";\nexport const due = total([1]);\n",
    "src/types.ts": "import type { total } from \"./cart\";\n",
    "src/multi.tsx": "import {\n  other,\n  total,\n} from \"./cart\";\n",
    "src/index.ts": "export { total } from \"./cart\";\n",
    "src/lazy.ts": "export async function load() {\n  const { total } = await import(\"./cart\");\n  return total;\n}\n",
    "src/legacy.cjs": "const { total } = require(\"./cart\");\n",
    "src/note.js": "// total is computed in cart\n",
    "src/price.ts": "export const totalPrice = 1;\n",
    "src/both.ts": "import cart, { total } from \"./cart\";\n",
    "src/star.ts": "export * as total from \"./cart\";\n",
    "src/then.ts": "import(\"./cart\").then(({ total }) => total);\n",
    "src/req.cjs": "const total = require(\"./total\");\n",
    "src/alias.ts": "import { sum as total } from \"./math\";\nexport const t = total;\n",
    "src/barrel.ts": "export * from \"./cart\";\n",
    "src/outer.ts": "export * from \"./barrel.js\";\n",
    "src/named.ts": "export { total } from \"./cart\";\n",
    "src/named-barrel.ts": "export * from \"./named\";\n",
    "src/renamed.ts": "export { total as sum } from \"./cart\";\n",
    "src/renamed-barrel.ts": "export * from \"./renamed\";\n",
    "src/local.ts": "import { total } from \"./cart\";\nexport { total };\n",
    "src/local-barrel.ts": "export * from \"./local\";\n",
    "src/commented.ts": "export {\n  // the sum\n  total,\n} from \"./cart\";\n",
    "src/commented-barrel.ts": "export * from \"./commented\";\n",
    "src/unrelated-barrel.ts": "export * from \"./price\";\n",
    "src/shapes.ts": "export interface total { n: number }\n",
    "src/build/d.ts": "import { total } from \"../cart\";\n",
    "packages/app/package.json": "{}\n",
    "packages/app/dist/x.js": "import { total } from \"y\";\n",
    "packages/app/src/out/y.ts": "import { total } from \"../../../../src/cart\";\n",
    "node_modules/pkg/index.ts": "import { total } from \"../../src/cart\";\n",
    "dist/cart.js": "export function total() {}\n",
    "build/cart.js": "export function total() {}\n",
    ".next/server/page.js": "import { total } from \"x\";\n",
    "README.md": "total\n",
}


def run(*args):
    return subprocess.run([sys.executable, str(CALLERS), *args], capture_output=True, text=True, timeout=60)


class CallersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        for name, text in FILES.items():
            path = cls.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def json(self, symbol="total"):
        result = run(symbol, "--root", str(self.root), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        return {kind: sorted(hit["path"] for hit in hits) for kind, hits in data["files"].items()}

    def test_groups_each_file_by_kind(self):
        self.assertEqual(self.json(), {
            "defines": ["src/cart.ts", "src/shapes.ts"],
            "imports": ["packages/app/src/out/y.ts", "src/both.ts", "src/build/d.ts", "src/checkout.ts",
                        "src/legacy.cjs", "src/local.ts", "src/multi.tsx", "src/req.cjs", "src/types.ts"],
            "re-exports": ["src/barrel.ts", "src/commented-barrel.ts", "src/commented.ts", "src/index.ts",
                           "src/local-barrel.ts", "src/named-barrel.ts", "src/named.ts", "src/outer.ts",
                           "src/renamed.ts", "src/star.ts"],
            "dynamic imports": ["src/lazy.ts", "src/then.ts"],
            "mentions": ["src/alias.ts", "src/note.js"],
        })

    def test_line_numbers(self):
        data = json.loads(run("total", "--root", str(self.root), "--json").stdout)
        lines = {hit["path"]: hit["line"] for hits in data["files"].values() for hit in hits}
        self.assertEqual(lines["src/cart.ts"], 1)
        self.assertEqual(lines["src/lazy.ts"], 2)

    def test_skips_dependencies_and_build_output(self):
        found = ["/" + p for paths in self.json().values() for p in paths]
        for skipped in ("node_modules", "/dist/", ".next/", "README.md", "price.ts", "unrelated-barrel",
                        "renamed-barrel"):
            self.assertFalse([p for p in found if skipped in p], skipped)

    def test_text_matches_the_json(self):
        result = run("total", "--root", str(self.root))
        self.assertEqual(result.returncode, 0)
        expected = self.json()
        files = {p for paths in expected.values() for p in paths}
        self.assertIn("total: %d files" % len(files), result.stdout)
        parsed, kind = {}, None
        for line in result.stdout.splitlines():
            if line.startswith("    ") and kind:
                parsed.setdefault(kind, []).append(line.strip().rsplit(":", 1)[0])
            elif line.startswith("  ") and line.endswith(":"):
                kind = line.strip()[:-1]
        self.assertEqual({k: sorted(v) for k, v in parsed.items()}, expected)

    def test_no_callers(self):
        result = run("nowhere", "--root", str(self.root))
        self.assertEqual(result.returncode, 0)
        self.assertIn("no callers found", result.stdout)
        self.assertEqual(json.loads(run("nowhere", "--root", str(self.root), "--json").stdout)["files"], {})

    def test_bad_usage(self):
        self.assertEqual(run("total", "--root", str(self.root / "missing")).returncode, 2)
        self.assertEqual(run("not a symbol", "--root", str(self.root)).returncode, 2)


if __name__ == "__main__":
    unittest.main()
