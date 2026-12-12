#!/usr/bin/env python3
"""repro.py, suppression.py and the hook that reports suppressions an edit added."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN / "skills" / "typescript-debugging" / "scripts"
REPRO = SCRIPTS / "repro.py"
HOOK = PLUGIN / "scripts" / "suppression_check.py"

sys.path.insert(0, str(SCRIPTS))
import suppression  # noqa: E402

HAS_GIT = shutil.which("git") is not None


def run(script, *args, stdin=None, cwd=None):
    return subprocess.run([sys.executable, str(script), *args], input=stdin, capture_output=True,
                          text=True, cwd=cwd, timeout=120)


def py(code):
    """A shell command that runs a line of Python, quoted for the platform's shell."""
    return '"%s" -c "%s"' % (sys.executable, code)


class ReproTest(unittest.TestCase):
    def test_every_run_passes(self):
        result = run(REPRO, "--cmd", py("pass"), "--times", "3")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("3 runs: 3 passed, 0 failed", result.stdout)
        self.assertIn("passes every time", result.stdout)

    def test_every_run_fails(self):
        result = run(REPRO, "--cmd", py("raise SystemExit(1)"), "--times", "3")
        self.assertEqual(result.returncode, 1)
        self.assertIn("3 runs: 0 passed, 3 failed", result.stdout)
        self.assertIn("fails every time", result.stdout)

    def test_an_intermittent_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            counter = Path(tmp) / "n"
            code = ("import pathlib;p=pathlib.Path(r'%s');n=int(p.read_text()) if p.exists() else 0;"
                    "p.write_text(str(n+1));raise SystemExit(n%%2)") % counter
            result = run(REPRO, "--cmd", py(code), "--times", "4")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("4 runs: 2 passed, 2 failed", result.stdout)
        self.assertIn("intermittent", result.stdout)

    def test_json(self):
        result = run(REPRO, "--cmd", py("pass"), "--times", "2", "--json")
        data = json.loads(result.stdout)
        self.assertEqual((data["runs"], data["passed"], data["failed"], data["verdict"]), (2, 2, 0, "pass"))

    def test_runs_in_the_given_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "marker").write_text("x", encoding="utf-8")
            code = "import os;raise SystemExit(0 if os.path.exists('marker') else 1)"
            result = run(REPRO, "--cmd", py(code), "--times", "1", "--dir", tmp)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_bad_usage(self):
        self.assertEqual(run(REPRO, "--cmd", py("pass"), "--times", "0").returncode, 2)
        self.assertEqual(run(REPRO, "--times", "2").returncode, 2)
        self.assertEqual(run(REPRO, "--cmd", py("pass"), "--dir", "/no/such/folder").returncode, 2)


class SuppressionTest(unittest.TestCase):
    ADDED = {
        "any": "const x = value as any;",
        "any annotation": "function f(v: any) {}",
        "unknown as": "const x = value as unknown as User;",
        "ts-ignore": "// @ts-ignore\nfoo();",
        "ts-nocheck": "// @ts-nocheck",
        "ts-expect-error": "// @ts-expect-error\nfoo();",
        "eslint": "// eslint-disable-next-line react-hooks/exhaustive-deps",
        "biome": "// biome-ignore lint/suspicious/noExplicitAny: legacy",
        "empty catch": "try { a(); } catch (e) {}",
        "empty catch no binding": "try { a(); } catch {}",
        "noop rejection": "load().catch(() => {});",
        "skip": "it.skip('totals', () => {});",
        "only": "test.only('totals', () => {});",
        "xit": "xit('totals', () => {});",
        "non-null": "const name = user!.name;",
        "hydration": "<time suppressHydrationWarning>{now}</time>",
    }

    def test_each_pattern_is_reported_when_added(self):
        for name, text in self.ADDED.items():
            with self.subTest(pattern=name):
                self.assertTrue(suppression.added("", text), name)

    def test_ordinary_code_is_not_reported(self):
        for text in ("if (a !== b) {}", "if (a != b) {}", "const ok = !done;", "const company = 1;",
                     "try { a(); } catch (e) { log(e); }", "it('totals', () => {});",
                     "const anyway = 1;", "profit(1);", "load().catch((e) => report(e));"):
            with self.subTest(text=text):
                self.assertEqual(suppression.added("", text), [])

    def test_only_an_increase_counts(self):
        before = "// eslint-disable-next-line no-console\nconsole.log(1);\n"
        after = before + "export const two = 2;\n"
        self.assertEqual(suppression.added(before, after), [])
        self.assertTrue(suppression.added(before, after + "// eslint-disable-next-line\n"))

    def test_code_suffixes(self):
        for name in ("a.ts", "a.tsx", "a.js", "a.jsx", "a.mjs", "a.cjs", "a.mts", "a.cts"):
            self.assertTrue(suppression.is_code(Path(name)), name)
        for name in ("a.py", "a.md", "a.json", "a.d.ts.map"):
            self.assertFalse(suppression.is_code(Path(name)), name)


@unittest.skipUnless(HAS_GIT, "git is not installed")
class HookTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.git("config", "commit.gpgsign", "false")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def commit(self, name, text):
        (self.repo / name).write_text(text, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-q", "-m", "add " + name)

    def hook(self, path, tool="Edit"):
        event = {"tool_name": tool, "tool_input": {"file_path": str(path)}}
        return run(HOOK, stdin=json.dumps(event))

    def test_reports_a_suppression_the_edit_added(self):
        self.commit("cart.ts", "export const total = (n: number) => n;\n")
        (self.repo / "cart.ts").write_text("export const total = (n: any) => n as any;\n", encoding="utf-8")
        result = self.hook(self.repo / "cart.ts")
        self.assertEqual(result.returncode, 0)
        self.assertIn("cart.ts", result.stdout)
        self.assertIn("`any`", result.stdout)

    def test_silent_when_the_count_did_not_grow(self):
        self.commit("cart.ts", "// eslint-disable-next-line no-console\nconsole.log(1);\n")
        (self.repo / "cart.ts").write_text(
            "// eslint-disable-next-line no-console\nconsole.log(2);\nexport const x = 1;\n", encoding="utf-8")
        result = self.hook(self.repo / "cart.ts")
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_an_untracked_file_counts_from_empty(self):
        self.commit("README.md", "x\n")
        (self.repo / "new.ts").write_text("// @ts-ignore\nfoo();\n", encoding="utf-8")
        result = self.hook(self.repo / "new.ts", tool="Write")
        self.assertIn("new.ts", result.stdout)

    def test_a_repo_with_no_commit_counts_from_empty(self):
        (self.repo / "new.ts").write_text("test.only('x', () => {});\n", encoding="utf-8")
        self.assertIn("new.ts", self.hook(self.repo / "new.ts").stdout)

    def test_a_file_in_a_subfolder(self):
        (self.repo / "src").mkdir()
        self.commit("src/a.ts", "export const a = 1;\n")
        (self.repo / "src" / "a.ts").write_text("export const a = b!.c;\n", encoding="utf-8")
        self.assertIn("a.ts", self.hook(self.repo / "src" / "a.ts").stdout)

    def test_silent_cases(self):
        (self.repo / "a.py").write_text("x = 1  # type: ignore\n", encoding="utf-8")
        cases = [
            json.dumps({"tool_input": {"file_path": str(self.repo / "a.py")}}),
            json.dumps({"tool_input": {"file_path": str(self.repo / "missing.ts")}}),
            json.dumps({"tool_input": {}}),
            json.dumps(["not", "an", "event"]),
            "not json",
            "",
        ]
        for stdin in cases:
            with self.subTest(stdin=stdin[:40]):
                result = run(HOOK, stdin=stdin)
                self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_silent_outside_a_git_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.ts"
            path.write_text("const x = y as any;\n", encoding="utf-8")
            result = self.hook(path)
        self.assertEqual((result.returncode, result.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
