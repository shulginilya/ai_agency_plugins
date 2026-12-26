#!/usr/bin/env python3
"""Every skill lives in plugins/_shared/skills; validate says so, and names the folders a move leaves behind (#321)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _helpers  # noqa: F401
from tools.apkit.model import load_plugin
from tools.apkit.validate import validate_plugin

ROOT = Path(__file__).resolve().parent.parent
DESCRIPTION = "Does a specific, describable thing to a specific kind of input. Use when the user asks for exactly that."


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def skill(folder: Path, name: str) -> None:
    write(folder / name / "SKILL.md", "---\nname: %s\ndescription: %s\n---\n\nBody.\n" % (name, DESCRIPTION))


def plugin(plugins: Path, name: str, shared=()) -> Path:
    manifest = {"name": name, "version": "0.1.0", "description": DESCRIPTION, "license": "MIT"}
    if shared:
        manifest["shared_skills"] = list(shared)
    write(plugins / name / "plugin.json", json.dumps(manifest))
    return plugins / name


class SkillsLiveInSharedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plugins = self.root / "plugins"
        skill(self.plugins / "_shared" / "skills", "shared-one")

    def report(self, root: Path):
        return validate_plugin(load_plugin(root), strict=True)

    def test_a_plugins_own_skill_is_a_warning_naming_where_it_belongs(self):
        root = plugin(self.plugins, "qa", shared=["shared-one"])
        skill(root / "skills", "testing")
        report = self.report(root)
        found = [f.message for f in report.warnings if "testing" in f.message]
        self.assertEqual(len(found), 1, [str(f) for f in report.findings])
        self.assertIn("plugins/_shared/skills/testing", found[0])
        self.assertIn("shared_skills", found[0])
        self.assertFalse(report.ok(strict=True))

    def test_a_plugin_whose_skills_are_all_shared_passes(self):
        report = self.report(plugin(self.plugins, "qa", shared=["shared-one"]))
        self.assertTrue(report.ok(strict=True), [str(f) for f in report.findings])

    def test_notes_and_skill_trainer_keep_their_own_skills(self):
        for name in ("notes", "skill-trainer", "_template"):
            with self.subTest(plugin=name):
                root = plugin(self.plugins, name)
                skill(root / "skills", name + "-skill")
                report = self.report(root)
                self.assertEqual([str(f) for f in report.findings if "_shared/skills" in f.message], [])

    def test_a_plugin_outside_a_plugins_folder_with_shared_is_left_alone(self):
        root = plugin(self.root / "elsewhere", "solo")
        skill(root / "skills", "solo-skill")
        self.assertTrue(self.report(root).ok(strict=True))

    def test_a_folder_holding_only_caches_is_a_note_not_a_warning(self):
        root = plugin(self.plugins, "qa", shared=["shared-one"])
        write(root / "skills" / "testing" / "scripts" / "__pycache__" / "x.cpython-310.pyc", "")
        report = self.report(root)
        notes = [f for f in report.findings if f.level == "note"]
        self.assertEqual(len(notes), 1, [str(f) for f in report.findings])
        self.assertIn("qa/skills/testing", notes[0].where + " " + notes[0].message)
        self.assertIn("can be deleted", notes[0].message)
        self.assertTrue(report.ok(strict=True))

    def test_the_cli_prints_the_note_and_still_passes_strict(self):
        write(self.root / "tools" / "apkit" / "__main__.py", "")  # unused: the repo's apkit runs, rooted here
        root = plugin(self.plugins, "qa", shared=["shared-one"])
        write(root / "skills" / "testing" / "__pycache__" / "x.pyc", "")
        done = subprocess.run([sys.executable, "-m", "tools.apkit", "--root", str(self.root), "validate", "--strict",
                               "--plugin", "qa"], cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("note", done.stdout)
        self.assertIn("can be deleted", done.stdout)

    def test_the_repository_follows_the_rule(self):
        for root in sorted(p for p in (ROOT / "plugins").iterdir() if (p / "plugin.json").is_file()):
            with self.subTest(plugin=root.name):
                report = validate_plugin(load_plugin(root), strict=True)
                self.assertEqual([str(f) for f in report.warnings if "_shared/skills" in f.message], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
