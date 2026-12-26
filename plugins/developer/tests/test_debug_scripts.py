#!/usr/bin/env python3
"""Smoke tests for the scripts, hook and MCP server developer ships for debugging (root-cause-analysis, regression-triage)."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
RCA = PLUGIN.parent / "_shared" / "skills" / "root-cause-analysis" / "scripts"
TRIAGE = PLUGIN.parent / "_shared" / "skills" / "regression-triage" / "scripts"
REPRO = RCA / "repro.py"
SUPPRESSION = RCA / "suppression.py"
BISECT = TRIAGE / "git_bisect.py"
HISTORY = TRIAGE / "history.py"
HOOK = PLUGIN / "scripts" / "symptom_suppression_check.py"
MCP_SERVER = PLUGIN / "mcp" / "server.py"

sys.path.insert(0, str(RCA))
sys.path.insert(0, str(TRIAGE))


def run(args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True, check=False, **kwargs)


def _clear_readonly(func, path, _info):
    """rmtree error handler: git marks its object files read-only, and on Windows
    a read-only file cannot be deleted at all. Clear the bit and retry."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


@contextlib.contextmanager
def temp_dir():
    """A temporary directory that also deletes cleanly when it holds a git repo.

    tempfile.TemporaryDirectory cannot: its cleanup is a plain shutil.rmtree, which
    raises PermissionError on Windows the moment it reaches .git/objects.
    """
    path = tempfile.mkdtemp()
    try:
        yield path
    finally:
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_clear_readonly)
        else:
            shutil.rmtree(path, onerror=_clear_readonly)


def init_repo(path: Path) -> None:
    run(["git", "init", "-q"], cwd=path)
    run(["git", "config", "user.email", "t@example.com"], cwd=path)
    run(["git", "config", "user.name", "Test"], cwd=path)
    run(["git", "config", "commit.gpgsign", "false"], cwd=path)


def commit(path: Path, message: str) -> str:
    run(["git", "add", "-A"], cwd=path)
    run(["git", "commit", "-qm", message], cwd=path)
    return run(["git", "rev-parse", "HEAD"], cwd=path).stdout.strip()


def quoted(*parts: str) -> str:
    return " ".join('"%s"' % part for part in parts)


class TempDirTest(unittest.TestCase):
    def test_a_git_repo_cleans_up(self):
        """git writes read-only object files; on Windows those block rmtree outright,
        which failed every git-using test in this suite during teardown."""
        with temp_dir() as tmp:
            repo = Path(tmp)
            init_repo(repo)
            (repo / "a.txt").write_text("x\n", encoding="utf-8")
            commit(repo, "first")
            objects = list((repo / ".git" / "objects").rglob("*"))
            self.assertTrue([p for p in objects if p.is_file()], "expected git objects to exist")
        self.assertFalse(Path(tmp).exists(), "the temporary directory must be gone")


class DiscoveryTest(unittest.TestCase):
    def test_reads_package_json_and_lockfile(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(
                json.dumps({"scripts": {"test": "vitest run", "lint": "eslint ."}}), encoding="utf-8"
            )
            (root / "pnpm-lock.yaml").write_text("lockfileVersion: 9\n", encoding="utf-8")

            result = run([sys.executable, str(REPRO), "--cwd", str(root), "--discover", "--json"])
            self.assertEqual(result.returncode, 0, result.stderr)
            found = json.loads(result.stdout)
            self.assertEqual(found["package_manager"], "pnpm")
            self.assertEqual(found["framework"], "vitest")
            self.assertIn("pnpm run test", [c["command"] for c in found["commands"]])

    def test_single_test_command_uses_the_framework_selector(self):
        with temp_dir() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
            result = run(
                [sys.executable, str(REPRO), "--cwd", str(root), "--test", "order total", "--print"]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), 'pytest -x -q -k "order total"')

    def test_no_declared_checks_is_exit_two_not_a_guess(self):
        with temp_dir() as tmp:
            result = run([sys.executable, str(REPRO), "--cwd", tmp, "--discover"])
            self.assertEqual(result.returncode, 2)
            self.assertIn("no checks declared", result.stdout)


class ReproRunTest(unittest.TestCase):
    def _run_cmd(self, command: str, times: int, cwd: str):
        return run(
            [sys.executable, str(REPRO), "--cwd", cwd, "--cmd", command, "--times", str(times), "--json"]
        )

    def test_deterministic_pass_and_fail_have_different_exit_codes(self):
        with temp_dir() as tmp:
            ok = self._run_cmd(quoted(sys.executable, "-c", "pass"), 3, tmp)
            self.assertEqual(ok.returncode, 0)
            self.assertEqual(json.loads(ok.stdout)["verdict"], "deterministic-pass")

            bad = self._run_cmd(quoted(sys.executable, "-c", "raise SystemExit(1)"), 3, tmp)
            self.assertEqual(bad.returncode, 1)
            self.assertEqual(json.loads(bad.stdout)["verdict"], "deterministic-fail")

    def test_intermittent_failure_is_reported_as_its_own_verdict(self):
        with temp_dir() as tmp:
            counter = Path(tmp) / "count.txt"
            flaky = Path(tmp) / "flaky.py"
            flaky.write_text(
                "import pathlib, sys\n"
                "p = pathlib.Path(%r)\n"
                "n = int(p.read_text()) if p.exists() else 0\n"
                "p.write_text(str(n + 1))\n"
                "sys.exit(n %% 2)\n" % str(counter),
                encoding="utf-8",
            )
            result = self._run_cmd(quoted(sys.executable, str(flaky)), 4, tmp)
            self.assertEqual(result.returncode, 3, "mixed results must not look like a clean pass")
            self.assertEqual(json.loads(result.stdout)["verdict"], "intermittent")


class SuppressionTest(unittest.TestCase):
    def test_flags_swallowed_failures_and_stays_quiet_on_clean_code(self):
        import suppression

        self.assertTrue(suppression.scan("try { charge() } catch (e) {}\n"))
        self.assertTrue(suppression.scan("try:\n    charge()\nexcept Exception:\n    pass\n"))
        self.assertTrue(suppression.scan("it.skip('totals', () => {})\n"))
        self.assertEqual(suppression.scan("export const add = (a, b) => a + b\n"), [])
        self.assertEqual(
            suppression.scan("try:\n    charge()\nexcept ValueError:\n    log.warning('retry')\n"), []
        )


class HookTest(unittest.TestCase):
    def _hook(self, filename: str, contents: str) -> str:
        with temp_dir() as tmp:
            path = Path(tmp) / filename
            path.write_text(contents, encoding="utf-8")
            event = json.dumps({"tool_input": {"file_path": str(path)}})
            result = run([sys.executable, str(HOOK)], input=event)
            self.assertEqual(result.returncode, 0, "the hook must never block an edit")
            return result.stdout

    def test_notices_a_symptom_fix(self):
        self.assertIn("empty catch", self._hook("cart.ts", "try { charge() } catch (e) {}\n"))

    def test_quiet_on_clean_code_and_non_code(self):
        self.assertEqual(self._hook("cart.ts", "export const add = (a, b) => a + b\n").strip(), "")
        self.assertEqual(self._hook("notes.md", "try { x() } catch (e) {}\n").strip(), "")

    def test_malformed_event_is_ignored(self):
        result = run([sys.executable, str(HOOK)], input="not json")
        self.assertEqual(result.returncode, 0)


class HistoryTest(unittest.TestCase):
    def test_reports_commits_and_blame_for_a_range(self):
        with temp_dir() as tmp:
            repo = Path(tmp)
            init_repo(repo)
            (repo / "total.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
            commit(repo, "first")
            (repo / "total.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
            commit(repo, "second")

            result = run(
                [sys.executable, str(HISTORY), "total.py", "--cwd", str(repo), "--lines", "1-3", "--json"]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(len(report["commits"]), 2)
            self.assertEqual({"first", "second"}, {c["subject"] for c in report["commits"]})
            self.assertEqual(sum(entry["lines"] for entry in report["blame"]), 3)
            self.assertTrue(any(c["added"] for c in report["commits"]), "numstat must attach to its own commit")

    def test_untracked_path_exits_two(self):
        with temp_dir() as tmp:
            repo = Path(tmp)
            init_repo(repo)
            (repo / "a.txt").write_text("x\n", encoding="utf-8")
            commit(repo, "first")
            result = run([sys.executable, str(HISTORY), "nope.txt", "--cwd", str(repo)])
            self.assertEqual(result.returncode, 2)


class CulpritParsingTest(unittest.TestCase):
    """git changed this line's wording: 2.34 says `is the first bad commit`, newer
    versions quote it as `is the first 'bad' commit`. A literal substring match
    passed on the 2.34 dev box and silently dropped the answer on CI's newer git,
    so the parser is tested against both spellings rather than against whichever
    git happens to be installed."""

    OLD = "abc1234def5678 is the first bad commit\ncommit abc1234def5678\n"
    NEW = "abc1234def5678 is the first 'bad' commit\ncommit abc1234def5678\n"

    def test_accepts_both_git_spellings(self):
        import git_bisect

        self.assertEqual(git_bisect.parse_culprit(self.OLD), "abc1234def5678")
        self.assertEqual(git_bisect.parse_culprit(self.NEW), "abc1234def5678")

    def test_no_conclusion_is_an_empty_string(self):
        import git_bisect

        self.assertEqual(git_bisect.parse_culprit("Bisecting: 3 revisions left\n"), "")


class BisectTest(unittest.TestCase):
    def _repo_with_a_regression(self, tmp: str):
        repo = Path(tmp)
        init_repo(repo)
        (repo / "value.txt").write_text("ok\n", encoding="utf-8")
        good = commit(repo, "c0")
        for index in range(1, 6):
            (repo / ("note%d.txt" % index)).write_text("n\n", encoding="utf-8")
            if index == 3:
                (repo / "value.txt").write_text("bug\n", encoding="utf-8")
            commit(repo, "c%d" % index)

        verdict = repo / "verdict.py"
        verdict.write_text(
            "import pathlib, sys\n"
            "text = pathlib.Path('value.txt').read_text()\n"
            "sys.exit(1 if 'bug' in text else 0)\n",
            encoding="utf-8",
        )
        # keep the verdict script out of the bisected history
        (repo / ".git" / "info").mkdir(parents=True, exist_ok=True)
        (repo / ".git" / "info" / "exclude").write_text("verdict.py\n", encoding="utf-8")
        return repo, good, quoted(sys.executable, str(verdict))

    def _check(self, repo, command, *more):
        return run([sys.executable, str(BISECT), "--cwd", str(repo), "--check", "--cmd", command, *more])

    def _alternating(self, repo):
        """A verdict that fails every second run, counted outside the repository's tracked files."""
        count = repo / ".git" / "runs"
        script = repo / ".git" / "flaky.py"
        script.write_text("import pathlib, sys\np = pathlib.Path(%r)\n"
                          "n = int(p.read_text()) if p.exists() else 0\np.write_text(str(n + 1))\n"
                          "print('run', n + 1, 'failed' if n %% 2 else 'passed')\n"
                          "sys.exit(n %% 2)\n" % str(count), encoding="utf-8")
        return quoted(sys.executable, str(script)), count

    def test_run_prints_a_name_that_is_not_ascii_whatever_the_console(self):
        for encoding in ("utf-8", "cp1252"):  # git's default, and one that only --encoding=UTF-8 undoes
            with self.subTest(encoding):
                self._prints_jose(encoding)

    def _prints_jose(self, encoding):
        with temp_dir() as tmp:
            repo, good, command = self._repo_with_a_regression(tmp)
            (repo / "value.txt").write_text("ok\n", encoding="utf-8")
            base = commit(repo, "fixed")
            (repo / "value.txt").write_text("bug\n", encoding="utf-8")
            bad = commit(repo, "bad")
            # the same commit by Jos\u00e9, its bytes written in the repository's commit encoding
            run(["git", "config", "i18n.commitEncoding", encoding], cwd=repo)
            tree = run(["git", "rev-parse", bad + "^{tree}"], cwd=repo).stdout.strip()
            who = "Jos\u00e9 <t@example.com> 1700000000 +0000"
            raw = "tree %s\nparent %s\nauthor %s\ncommitter %s\nencoding %s\n\ncaf\u00e9\n" % (
                tree, base, who, who, encoding)
            made = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], cwd=str(repo), check=True,
                                  input=raw.encode(encoding), stdout=subprocess.PIPE).stdout.decode("ascii").strip()
            run(["git", "reset", "-q", "--hard", made], cwd=repo)
            # what Windows does: text read and printed with the code page, not UTF-8
            shim = ("import locale, runpy, subprocess, sys\n"
                    "real = subprocess.Popen.__init__\n"
                    "def init(self, *a, **k):\n"
                    "    if (k.get('text') or k.get('universal_newlines')) and not k.get('encoding'):\n"
                    "        k['encoding'] = 'cp1252'\n"
                    "    real(self, *a, **k)\n"
                    "subprocess.Popen.__init__ = init\n"
                    "sys.argv = sys.argv[1:]\n"
                    "runpy.run_path(sys.argv[0], run_name='__main__')\n")
            result = subprocess.run([sys.executable, "-c", shim, str(BISECT), "--cwd", str(repo), "--good", base,
                                     "--cmd", command, "--run"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    check=False, env=dict(os.environ, PYTHONIOENCODING="cp1252"))
        out = result.stdout.decode("utf-8")
        self.assertIn("Jos\u00e9", out, result.stderr)
        self.assertIn("caf\u00e9", out)

    def test_check_says_whether_the_verdict_is_steady_and_changes_nothing(self):
        with temp_dir() as tmp:
            repo, good, command = self._repo_with_a_regression(tmp)
            flaky, _ = self._alternating(repo)
            (repo / "value.txt").write_text("bug, uncommitted\n", encoding="utf-8")  # a dirty tree is fine here

            def state():
                return [run(["git", *a], cwd=repo).stdout
                        for a in (("rev-parse", "HEAD"), ("status", "--porcelain"), ("diff",))]

            before = state()
            for cmd, code, said in ((quoted(sys.executable, "-c", "pass"), 0, "passed 5 of 5"),
                                    (command, 1, "failed 5 of 5"), (flaky, 3, "failed 2 of 5")):
                with self.subTest(code=code):
                    done = self._check(repo, cmd)
                    self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                    self.assertIn(said, done.stdout)
            self.assertEqual(state(), before)
            self.assertFalse((repo / ".git" / "BISECT_START").exists())

    def test_check_runs_the_verdict_as_often_as_asked(self):
        with temp_dir() as tmp:
            repo, _, _ = self._repo_with_a_regression(tmp)
            flaky, count = self._alternating(repo)
            done = self._check(repo, flaky, "--times", "4", "--json")
            self.assertEqual(json.loads(done.stdout),
                             {"verdict": "mixed", "runs": 4, "failures": 2, "output": "run 2 failed"})
            self.assertEqual(count.read_text(), "4")

    def test_check_runs_in_the_folder_it_is_given(self):
        with temp_dir() as tmp:
            repo, _, command = self._repo_with_a_regression(tmp)
            (repo / "value.txt").write_text("ok\n", encoding="utf-8")  # in any other folder the file is missing
            self.assertEqual(self._check(repo, command).returncode, 0)

    def test_check_shows_the_end_of_the_first_failing_run(self):
        with temp_dir() as tmp:
            repo, _, _ = self._repo_with_a_regression(tmp)
            done = self._check(repo, quoted(sys.executable, "-m", "no_such_module_xyz"))
            self.assertEqual(done.returncode, 1)
            self.assertIn("No module named no_such_module_xyz", done.stdout)
            noisy = quoted(sys.executable, "-c", "[print('line', i) for i in range(500)]; raise SystemExit(1)")
            done = self._check(repo, noisy)
            self.assertIn("line 499", done.stdout)
            self.assertNotIn("line 400\n", done.stdout)

    def test_check_shows_any_output_on_a_console_that_is_not_utf8(self):
        with temp_dir() as tmp:
            repo, _, _ = self._repo_with_a_regression(tmp)
            flaky, _ = self._alternating(repo)
            script = repo / ".git" / "flaky.py"
            text = script.read_text(encoding="utf-8")
            script.write_text(text.replace("sys.exit(", "sys.stdout.buffer.write(b'\\xe2\\x9d\\xaf \\xff\\n'); sys.exit("),
                              encoding="utf-8")
            done = subprocess.run([sys.executable, str(BISECT), "--cwd", str(repo), "--check", "--cmd", flaky],
                                  capture_output=True, check=False, env={**os.environ, "PYTHONIOENCODING": "cp1252"})
            self.assertEqual(done.returncode, 3, done.stderr)
            self.assertIn("\u276f", done.stdout.decode("utf-8"))

    def test_check_names_a_command_that_does_not_exist(self):
        with temp_dir() as tmp:
            repo, _, _ = self._repo_with_a_regression(tmp)
            done = self._check(repo, "no-such-command-xyz --now")
            self.assertEqual(done.returncode, 1 if os.name == "nt" else 2)  # cmd.exe has no code of its own for it
            self.assertIn("no-such-command-xyz", done.stdout + done.stderr)

    def test_check_tells_a_command_that_cannot_run_or_set_up_from_a_failing_one(self):
        with temp_dir() as tmp:
            repo, _, command = self._repo_with_a_regression(tmp)
            broken = quoted(sys.executable, "-c", "raise SystemExit(7)")
            self.assertEqual(self._check(repo, quoted(sys.executable, "-c", "raise SystemExit(127)")).returncode, 2)
            done = self._check(repo, command, "--setup", broken)
            self.assertEqual(done.returncode, 2)
            self.assertIn("setup", done.stderr)

    def test_check_needs_a_command_and_does_not_run_a_bisect(self):
        with temp_dir() as tmp:
            repo, good, command = self._repo_with_a_regression(tmp)
            self.assertEqual(run([sys.executable, str(BISECT), "--cwd", str(repo), "--check"]).returncode, 2)
            self.assertEqual(self._check(repo, command, "--good", good, "--run").returncode, 2)

    def test_plan_does_not_touch_the_repository(self):
        with temp_dir() as tmp:
            repo, good, command = self._repo_with_a_regression(tmp)
            head_before = run(["git", "rev-parse", "HEAD"], cwd=repo).stdout

            result = run(
                [sys.executable, str(BISECT), "--cwd", str(repo), "--good", good, "--cmd", command, "--json"]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            plan = json.loads(result.stdout)
            self.assertEqual(plan["commits"], 5)
            self.assertFalse(plan["blocking"])
            self.assertEqual(head_before, run(["git", "rev-parse", "HEAD"], cwd=repo).stdout)

    def test_finds_the_first_bad_commit_and_resets(self):
        with temp_dir() as tmp:
            repo, good, command = self._repo_with_a_regression(tmp)
            result = run(
                [sys.executable, str(BISECT), "--cwd", str(repo), "--good", good,
                 "--cmd", command, "--run", "--json"]
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            culprit = json.loads(result.stdout)["culprit"]
            self.assertTrue(culprit, "bisect should have identified a commit")
            subject = run(["git", "show", "-s", "--format=%s", culprit], cwd=repo).stdout.strip()
            self.assertEqual(subject, "c3")
            self.assertFalse(
                (repo / ".git" / "BISECT_START").exists(), "the repo must not be left mid-bisect"
            )

    def test_refuses_a_dirty_tree(self):
        with temp_dir() as tmp:
            repo, good, command = self._repo_with_a_regression(tmp)
            (repo / "value.txt").write_text("dirty\n", encoding="utf-8")
            result = run(
                [sys.executable, str(BISECT), "--cwd", str(repo), "--good", good, "--cmd", command, "--run"]
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("dirty", result.stderr)


class McpServerTest(unittest.TestCase):
    def _rpc(self, messages, cwd=None):
        payload = "\n".join(json.dumps(m) for m in messages) + "\n"
        result = run([sys.executable, str(MCP_SERVER)], input=payload, cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]

    def test_initialize_and_list_tools(self):
        responses = self._rpc(
            [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            ]
        )
        self.assertEqual(len(responses), 2, "notifications must not get a response")
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "developer")
        names = {tool["name"] for tool in responses[1]["result"]["tools"]}
        self.assertEqual(names, {"verify_commands", "find_callers", "dev_playbook", "repro_command", "change_history", "bug_playbook"})

    def test_playbook_returns_the_skill_reference(self):
        responses = self._rpc(
            [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "bug_playbook", "arguments": {"topic": "bug-classes"}}}]
        )
        result = responses[0]["result"]
        self.assertFalse(result["isError"])
        self.assertIn("symptom to mechanism", result["content"][0]["text"])

    def test_unknown_topic_is_a_tool_error_not_a_crash(self):
        responses = self._rpc(
            [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "bug_playbook", "arguments": {"topic": "nope"}}}]
        )
        self.assertTrue(responses[0]["result"]["isError"])

    def test_git_failure_inside_a_tool_does_not_kill_the_server(self):
        with temp_dir() as tmp:
            responses = self._rpc(
                [
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                     "params": {"name": "change_history", "arguments": {"path": "nope.txt", "cwd": tmp}}},
                    {"jsonrpc": "2.0", "id": 2, "method": "ping"},
                ],
                cwd=tmp,
            )
            self.assertTrue(responses[0]["result"]["isError"])
            self.assertEqual(responses[1]["result"], {}, "the server must still be alive")

    def test_unknown_method_returns_jsonrpc_error(self):
        responses = self._rpc([{"jsonrpc": "2.0", "id": 9, "method": "does/not/exist"}])
        self.assertEqual(responses[0]["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main(verbosity=2)
