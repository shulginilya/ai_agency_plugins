#!/usr/bin/env python3
"""tools/bootstrap/install_from_db.py without a database: its embedded scripts are current, it needs only the
standard library, and with no connection string it says what to do and writes nothing."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BOOTSTRAP = ROOT / "tools" / "bootstrap"
SCRIPT = BOOTSTRAP / "install_from_db.py"
sys.path.insert(0, str(BOOTSTRAP))
import build  # noqa: E402


class EmbeddedTests(unittest.TestCase):
    def test_the_embedded_scripts_are_the_shared_skills_scripts(self):
        done = subprocess.run([sys.executable, str(BOOTSTRAP / "build.py"), "--check"], capture_output=True,
                              text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("is current", done.stdout)

    def test_a_changed_source_is_named_as_stale(self):
        text = SCRIPT.read_text(encoding="utf-8")
        files = build.embedded()
        files["skills/plugin-freshness/scripts/dbinstall.py"] += "# changed\n"
        del files["skills/project-env/scripts/envfile.py"]
        altered = text.replace(build.current(text), build.section(files))
        self.assertEqual(build.stale(altered), ["skills/plugin-freshness/scripts/dbinstall.py",
                                                "skills/project-env/scripts/envfile.py"])

    def test_it_carries_every_script_it_imports_laid_out_as_a_built_plugin(self):
        namespace = {"__name__": "bootstrap_under_test"}
        exec(compile(SCRIPT.read_text(encoding="utf-8"), str(SCRIPT), "exec"), namespace)
        self.assertEqual(sorted(namespace["EMBEDDED"]), sorted(build.FILES))
        for folder in namespace["SCRIPTS"].values():
            self.assertTrue(any(path.startswith(folder + "/") for path in namespace["EMBEDDED"]), folder)

    def test_the_driver_pin_is_the_postgres_layers(self):
        embedded = json.loads(build.current(SCRIPT.read_text(encoding="utf-8"))[len(build.START):-len(build.END)]
                              .split("=", 1)[1])
        pin = (ROOT / "plugins" / "_shared" / "skills" / "postgres-layer" / "scripts" / "requirements.txt")
        self.assertEqual(embedded["skills/postgres-layer/scripts/requirements.txt"], pin.read_text(encoding="utf-8"))


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "home").mkdir()
        (self.root / "cwd").mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_AGENCY_", "PG", "PYTHON"))}
        self.env.update(HOME=str(self.root / "home"), USERPROFILE=str(self.root / "home"),
                        XDG_CONFIG_HOME=str(self.root / "config"), XDG_DATA_HOME=str(self.root / "data"),
                        TMPDIR=str(self.root / "tmp"), TEMP=str(self.root / "tmp"), TMP=str(self.root / "tmp"))
        (self.root / "tmp").mkdir()

    def run_script(self, *args, script=SCRIPT):
        # -I -S: no site-packages and no user path, so only the standard library can be imported
        return subprocess.run([sys.executable, "-I", "-S", str(script), *args], cwd=str(self.root / "cwd"),
                              capture_output=True, text=True, encoding="utf-8", env=self.env,
                              stdin=subprocess.DEVNULL, timeout=120)

    def files(self):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))

    def test_no_connection_string_and_no_terminal_says_what_to_do_and_writes_nothing(self):
        before = self.files()
        done = self.run_script()
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertTrue(done.stdout.startswith("Not done: The bootstrap needs your Neon connection string, which is "
                                               "asked for at a hidden prompt in your own terminal."), done.stdout)
        self.assertIn('python "%s"' % SCRIPT.resolve(), done.stdout)
        self.assertIn("Nothing was written", done.stdout)
        self.assertEqual(done.stdout.count("Not done:"), 1, done.stdout)  # it stops there, and reads no release
        self.assertEqual(done.stderr, "")
        self.assertEqual(self.files(), before)  # no config, no driver, no skills, and its own folder removed

    def test_connect_without_a_terminal_names_the_command_with_connect_and_writes_nothing(self):
        before = self.files()
        done = self.run_script("--connect")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn('`python "%s" --connect`' % SCRIPT.resolve(), done.stdout)
        self.assertEqual(done.stdout.count("Not done:"), 1, done.stdout)
        self.assertEqual(self.files(), before)

    def test_a_copy_without_its_scripts_refuses(self):
        bare = self.root / "bare.py"
        text = SCRIPT.read_text(encoding="utf-8")
        bare.write_text(text.replace(build.current(text), build.section({})), encoding="utf-8")
        done = self.run_script(script=bare)
        self.assertEqual(done.returncode, 2)
        self.assertIn("this copy carries no scripts", done.stdout)

    def test_help_prints_the_usage(self):
        done = self.run_script("--help")
        self.assertEqual(done.returncode, 0)
        self.assertIn("python install_from_db.py", done.stdout)
        for wrong in (["--bogus"], ["--connect", "--bogus"], ["extra"]):
            done = self.run_script(*wrong)
            self.assertEqual(done.returncode, 2, wrong)
            self.assertIn("python install_from_db.py", done.stdout)


if __name__ == "__main__":
    unittest.main()
