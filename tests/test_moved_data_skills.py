"""The memory and postgres servers and memory's session_index hook find the skills moved to _shared (#317).

Each runs from a plugin built alone (no ../_shared beside it) and from the source as git leaves it after an
update: the moved skill's old folder still there, holding only caches.
"""

from __future__ import annotations

import json
import os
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

MOVED = {"memory": "memory-keeping", "postgres": "registry"}
TOOLS = {"memory": "recall", "postgres": "list"}


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class MovedDataSkillsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        tmp = Path(cls._tmp.name)
        target = load_targets(ROOT / "targets", ["claude-code"])[0]
        plugins = tmp / "source" / "plugins"
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(ROOT / "plugins" / "_shared", plugins / "_shared", ignore=ignore)
        cls.roots = {}
        for name, skill in MOVED.items():
            # alone, so a path that only works beside the source fails
            built = build(load_plugin(ROOT / "plugins" / name), target, tmp / "built" / name).root
            shutil.copytree(ROOT / "plugins" / name, plugins / name, ignore=ignore)
            write(plugins / name / "skills" / skill / "scripts" / "__pycache__" / "x.pyc", "")
            cls.roots[name] = {"built": built, "source after a pull": plugins / name}
        # no connection string anywhere: nothing here may reach a real database
        home = tmp / "home"
        home.mkdir()
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_AGENCY", "CLAUDE"))}
        cls.env.update(HOME=str(home), USERPROFILE=str(home), CLAUDE_PROJECT_DIR=str(tmp / "project"))
        (tmp / "project").mkdir()

    def test_each_server_starts_and_lists_its_tools(self):
        sent = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
        for name, roots in self.roots.items():
            for where, root in roots.items():
                with self.subTest(plugin=name, where=where):
                    done = subprocess.run([sys.executable, str(root / "mcp" / "server.py")], input=sent,
                                          capture_output=True, text=True, check=False, env=self.env, timeout=60)
                    line = (done.stdout.splitlines() or [""])[0]
                    self.assertTrue(line.startswith("{"), done.stderr)
                    tools = [t["name"] for t in json.loads(line)["result"]["tools"]]
                    self.assertIn(TOOLS[name], tools)

    def test_the_session_hook_loads_the_memory_scripts(self):
        event = json.dumps({"cwd": str(Path(self._tmp.name) / "project")})
        for where, root in self.roots["memory"].items():
            with self.subTest(where=where):
                done = subprocess.run([sys.executable, str(root / "scripts" / "session_index.py")], input=event,
                                      capture_output=True, text=True, check=False, env=self.env, timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr)
                # with its scripts loaded and no connection string, it names the setup step; without them it
                # can only say "unexpected RuntimeError"
                self.assertIn("setup has not run", done.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
