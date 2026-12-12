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
CALLERS = PLUGIN / "skills" / "typescript-refactoring" / "scripts" / "callers.py"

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
            "defines": ["src/cart.ts"],
            "imports": ["src/checkout.ts", "src/legacy.cjs", "src/multi.tsx", "src/types.ts"],
            "re-exports": ["src/index.ts"],
            "dynamic imports": ["src/lazy.ts"],
            "mentions": ["src/note.js"],
        })

    def test_line_numbers(self):
        data = json.loads(run("total", "--root", str(self.root), "--json").stdout)
        lines = {hit["path"]: hit["line"] for hits in data["files"].values() for hit in hits}
        self.assertEqual(lines["src/cart.ts"], 1)
        self.assertEqual(lines["src/lazy.ts"], 2)

    def test_skips_dependencies_and_build_output(self):
        found = [p for paths in self.json().values() for p in paths]
        for skipped in ("node_modules", "dist/", "build/", ".next/", "README.md", "price.ts"):
            self.assertFalse([p for p in found if skipped in p], skipped)

    def test_text_matches_the_json(self):
        result = run("total", "--root", str(self.root))
        self.assertEqual(result.returncode, 0)
        self.assertIn("total: 8 files", result.stdout)
        for kind, paths in self.json().items():
            self.assertIn(kind + ":", result.stdout)
            for path in paths:
                self.assertIn(path, result.stdout)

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
