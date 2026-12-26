"""The servers and hooks find the skills moved to _shared: scrum-master's and developer's (#315), typescript-developer's (#316).

Each runs from a plugin built alone (no ../_shared beside it) and from the source as git leaves it after an
update: the moved skill's old folder still there, holding only caches.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _helpers import ROOT

from tools.apkit.build import build
from tools.apkit.model import load_plugin
from tools.apkit.targets import load_targets

MOVED = {"scrum-master": ("backlog-refinement", "sprint-planning"),
         "developer": ("feature-implementation", "root-cause-analysis", "safe-refactoring")}

CALLS = {
    "scrum-master": (("scrum_checklist", {"topic": "sprint-goal"}, "goal"),
                     ("scrum_checklist", {"topic": "invest"}, "INVEST"),
                     ("readiness_check", {"body": "As a user, I want x so that y.\n\nEstimate: 1"}, "ready")),
    "developer": (("dev_playbook", {"topic": "change-plan"}, "plan"),
                  ("dev_playbook", {"topic": "refactoring-moves"}, "refactor"),
                  ("bug_playbook", {"topic": "bug-classes"}, "bug"),
                  ("find_callers", {"symbol": "scan", "root": str(ROOT / "plugins" / "_shared" / "skills"
                                                                  / "root-cause-analysis")}, "suppression")),
}


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class MovedRoleSkillsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = Path(cls._tmp.name)
        target = load_targets(ROOT / "targets", ["claude-code"])[0]
        cls.roots = {}
        plugins = tmp / "source" / "plugins"
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(ROOT / "plugins" / "_shared", plugins / "_shared", ignore=ignore)
        for name, skills in MOVED.items():
            # alone, so a path that only works beside the source fails
            built = build(load_plugin(ROOT / "plugins" / name), target, tmp / "built" / name).root
            shutil.copytree(ROOT / "plugins" / name, plugins / name, ignore=ignore)
            for skill in skills:
                write(plugins / name / "skills" / skill / "scripts" / "__pycache__" / "x.pyc", "")
            cls.roots[name] = {"built": built, "source after a pull": plugins / name}

    def serve(self, root: Path, calls) -> list:
        sent = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                   "params": {"name": n, "arguments": a}}) + "\n"
                       for i, (n, a, _) in enumerate(calls))
        done = subprocess.run([sys.executable, str(root / "mcp" / "server.py")], input=sent,
                              capture_output=True, text=True, check=False)
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), len(calls), done.stderr)
        return [json.loads(line)["result"] for line in lines]

    def test_each_server_reads_its_moved_skills(self):
        for name, calls in CALLS.items():
            for where, root in self.roots[name].items():
                for result, (tool, args, said) in zip(self.serve(root, calls), calls):
                    with self.subTest(plugin=name, where=where, tool=tool, args=args):
                        text = result["content"][0]["text"]
                        self.assertFalse(result.get("isError"), text)
                        self.assertIn(said.lower(), text.lower())

    def test_the_suppression_hook_still_warns(self):
        code = write(Path(self._tmp.name) / "work" / "a.py", "try:\n    x()\nexcept Exception:\n    pass\n")
        event = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(code)}})
        for where, root in self.roots["developer"].items():
            with self.subTest(where=where):
                done = subprocess.run([sys.executable, str(root / "scripts" / "symptom_suppression_check.py")],
                                      input=event, capture_output=True, text=True, check=False)
                self.assertIn("developer: a.py now contains", done.stdout, done.stderr)


class MovedTypeScriptSkillsTest(unittest.TestCase):
    """typescript-developer's suppression hook reads typescript-debugging's patterns, wherever the skill lives (#316)."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = Path(cls._tmp.name)
        target = load_targets(ROOT / "targets", ["claude-code"])[0]
        built = build(load_plugin(ROOT / "plugins" / "typescript-developer"), target, tmp / "built").root
        plugins = tmp / "source" / "plugins"
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(ROOT / "plugins" / "_shared", plugins / "_shared", ignore=ignore)
        shutil.copytree(ROOT / "plugins" / "typescript-developer", plugins / "typescript-developer", ignore=ignore)
        for skill in ("typescript-debugging", "typescript-development", "typescript-refactoring"):
            write(plugins / "typescript-developer" / "skills" / skill / "scripts" / "__pycache__" / "x.pyc", "")
        cls.roots = {"built": built, "source after a pull": plugins / "typescript-developer"}

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_the_suppression_hook_still_warns(self):
        repo = Path(self._tmp.name) / "repo"
        code = write(repo / "a.ts", "const x = y;\n")
        for args in (("init", "-q"), ("add", "."), ("-c", "user.email=t@example.com", "-c", "user.name=T",
                                                   "-c", "commit.gpgsign=false", "commit", "-q", "-m", "first")):
            subprocess.run(["git", *args], cwd=repo, check=True)
        write(code, "const x = y as any;\n")
        event = json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(code)}})
        for where, root in self.roots.items():
            with self.subTest(where=where):
                done = subprocess.run([sys.executable, str(root / "scripts" / "suppression_check.py")],
                                      input=event, capture_output=True, text=True, check=False)
                self.assertIn("typescript-developer: this edit added to a.ts", done.stdout, done.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
