#!/usr/bin/env python3
"""repro.py, suppression.py and the hook that reports suppressions an edit added."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "typescript-debugging" / "scripts"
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
        result = run(REPRO, "--cmd", py("import sys;print('boom');sys.exit(1)"), "--times", "3")
        self.assertEqual(result.returncode, 1)
        self.assertIn("3 runs: 0 passed, 3 failed", result.stdout)
        self.assertIn("fails every time", result.stdout)
        self.assertIn("first failure (run 1, exit 1):", result.stdout)
        self.assertIn("  boom", result.stdout)

    def test_a_run_that_times_out_is_not_a_reproduction(self):
        result = run(REPRO, "--cmd", py("import time;time.sleep(20)"), "--times", "2", "--timeout", "1")
        self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
        self.assertIn("2 runs: 0 passed, 0 failed, 2 timed out", result.stdout)
        self.assertIn("hangs", result.stdout)

    def test_a_command_that_cannot_run_is_not_a_reproduction(self):
        result = run(REPRO, "--cmd", "no-such-command-for-repro-test", "--times", "3")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("could not run", result.stdout)
        self.assertIn("1 runs", result.stdout)  # it stops at the first run

    def test_a_timeout_kills_the_whole_process_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "marker"
            script = Path(tmp) / "tree.py"
            grandchild = "import time, pathlib; time.sleep(3); pathlib.Path(%r).write_text('x')" % str(marker)
            script.write_text("import subprocess, sys, time\n"
                              "subprocess.Popen([sys.executable, '-c', %r])\n"
                              "time.sleep(30)\n" % grandchild, encoding="utf-8")
            result = run(REPRO, "--cmd", '"%s" "%s"' % (sys.executable, script), "--timeout", "1")
            self.assertEqual(result.returncode, 4, result.stdout + result.stderr)
            time.sleep(4)
            self.assertFalse(marker.exists(), "the grandchild outlived the timeout")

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
        "any with initializer": "let x: any = foo();",
        "any parameter default": "function f(a: any = 1) {}",
        "any type argument": "const m: Record<string, any> = {};",
        "any array argument": "const xs: Array<any> = [];",
        "any angle cast": "const x = <any>y;",
        "oxlint": "// oxlint-disable-next-line no-console",
        "fit": "fit('t', () => {});",
        "fdescribe": "fdescribe('t', () => {});",
        "describe.skip": "describe.skip('t', () => {});",
        "describe.only": "describe.only('t', () => {});",
        "noop rejection, bare parameter": "load().catch(e => {});",
        "noop rejection, undefined": "load().catch(() => undefined);",
        "noop rejection, null": "load().catch((e) => null);",
        "non-null argument": "f(user!);",
        "non-null in an array": "const pair = [a!, b];",
        "non-null at end of line": "return value!\n",
        "non-null assigned at end of line": "const v = user!\n",
        "non-null assigned, CRLF": "const v = get()!\r\n",
        "non-null before a chained call": "const v = user!\n  .name;",
        "non-null after a call with a string": 'const root = document.getElementById("root")!\n',
        "non-null after a call, single quotes": "const ctx = canvas.getContext('2d')!\n",
        "non-null in an arrow body": "const f = () => user!\n",
        "non-null as a property value": "const o = {\n  name: user!\n}\n",
        "non-null in a ternary": "const v = cond ? a : b!\n",
        "non-null after a generic call": "const el = document.querySelector<HTMLDivElement>('#app')!\n",
        "non-null after a template literal": "const v = map.get(`${a}`)!\n",
        "non-null before as": "const x = y! as Foo;",
    }

    def test_each_pattern_is_reported_when_added(self):
        for name, text in self.ADDED.items():
            with self.subTest(pattern=name):
                self.assertTrue(suppression.added("", text), name)

    def test_ordinary_code_is_not_reported(self):
        for text in ("if (a !== b) {}", "if (a != b) {}", "const ok = !done;", "const company = 1;",
                     "try { a(); } catch (e) { log(e); }", "it('totals', () => {});",
                     "const anyway = 1;", "profit(1);", "load().catch((e) => report(e));",
                     "if (a!==b) {}", "if (a!=b) {}", "fitAddon.fit();", "term.fdescribe(x);",
                     'const s = "Done!";', "const s = 'Wow! Great';", "const t = `Hi!`;",
                     "const m: Map<string, number> = new Map();", "type Company = { many: number };",
                     "// done!\n", "<h1>\n    Welcome back!\n  </h1>", "Hello, world!\n", "/* wow! */",
                     " * Note: this is it!\n", "const t = 'end!'\n", "// we return early!\n", "// a = b!\n",
                     "/* a = b! */\n", "<p>\n  Click to return home!\n</p>\n", "<p>\n  Total = 10!\n</p>\n",
                     "<p className=\"x\">\n  Done: all set!\n</p>\n"):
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

    def context(self, result):
        """The text the hook hands the model: hookSpecificOutput.additionalContext."""
        self.assertEqual(result.returncode, 0)
        if not result.stdout.strip():
            return ""
        out = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PostToolUse")
        return out["additionalContext"]

    def test_reports_a_suppression_the_edit_added(self):
        self.commit("cart.ts", "export const total = (n: number) => n;\n")
        (self.repo / "cart.ts").write_text("export const total = (n: any) => n as any;\n", encoding="utf-8")
        context = self.context(self.hook(self.repo / "cart.ts"))
        self.assertIn("cart.ts", context)
        self.assertIn("`any`", context)
        self.assertIn("removes the cause rather than the evidence", context)

    def test_a_moved_file_compares_with_its_staged_copy(self):
        self.commit("f.ts", "// eslint-disable-next-line no-console\nconsole.log(1);\n")
        self.git("mv", "f.ts", "g.ts")
        (self.repo / "g.ts").write_text(
            "// eslint-disable-next-line no-console\nconsole.log(2);\n", encoding="utf-8")
        self.assertEqual(self.context(self.hook(self.repo / "g.ts")), "")

    def test_silent_when_the_count_did_not_grow(self):
        self.commit("cart.ts", "// eslint-disable-next-line no-console\nconsole.log(1);\n")
        (self.repo / "cart.ts").write_text(
            "// eslint-disable-next-line no-console\nconsole.log(2);\nexport const x = 1;\n", encoding="utf-8")
        result = self.hook(self.repo / "cart.ts")
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_crlf_at_head_matches_the_file_read_back(self):
        self.git("config", "core.autocrlf", "false")
        (self.repo / "f.ts").write_bytes(b"const v = get()!\r\nexport const a = 1;\r\n")
        self.git("add", "f.ts")
        self.git("commit", "-q", "-m", "crlf")
        (self.repo / "f.ts").write_bytes(b"const v = get()!\r\nexport const a = 2;\r\n")
        self.assertEqual(self.context(self.hook(self.repo / "f.ts")), "")

    def test_an_untracked_file_counts_from_empty(self):
        self.commit("README.md", "x\n")
        (self.repo / "new.ts").write_text("// @ts-ignore\nfoo();\n", encoding="utf-8")
        self.assertIn("new.ts", self.context(self.hook(self.repo / "new.ts", tool="Write")))

    def test_a_repo_with_no_commit_counts_from_empty(self):
        (self.repo / "new.ts").write_text("test.only('x', () => {});\n", encoding="utf-8")
        self.assertIn("new.ts", self.context(self.hook(self.repo / "new.ts")))

    def test_a_file_in_a_subfolder(self):
        (self.repo / "src").mkdir()
        self.commit("src/a.ts", "export const a = 1;\n")
        (self.repo / "src" / "a.ts").write_text("export const a = b!.c;\n", encoding="utf-8")
        self.assertIn("a.ts", self.context(self.hook(self.repo / "src" / "a.ts")))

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
            event = {"tool_input": {"file_path": str(path)}}
            env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(Path(tmp).resolve().parent))
            result = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True,
                                    text=True, env=env, timeout=60)
        self.assertEqual((result.returncode, result.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
