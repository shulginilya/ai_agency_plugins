#!/usr/bin/env python3
"""shared_libs: a module in plugins/_shared/lib/ built into the scripts/ of each skill of a plugin that lists it (#234)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _helpers  # noqa: F401
from tools.apkit.build import build
from tools.apkit.model import SourceError, load_plugin
from tools.apkit.targets import load_targets

ROOT = Path(__file__).resolve().parent.parent


def write_plugin(root: Path, manifest_extra: dict, scripts: tuple = ("tool.py",)) -> Path:
    plugin = root / "plugins" / "demo"
    skill = plugin / "skills" / "own"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: own\ndescription: Own. Use when testing.\n---\nBody.\n")
    if scripts:
        (skill / "scripts").mkdir()
        for name in scripts:
            (skill / "scripts" / name).write_text("print('own')\n")
    bare = plugin / "skills" / "bare"
    bare.mkdir()
    (bare / "SKILL.md").write_text("---\nname: bare\ndescription: No scripts. Use when testing.\n---\nBody.\n")
    manifest = {"name": "demo", "version": "0.1.0", "license": "MIT", "description": "Demo. Use when testing."}
    manifest.update(manifest_extra)
    (plugin / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    return plugin


def write_lib(root: Path, name: str) -> Path:
    lib = root / "plugins" / "_shared" / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    path = lib / ("%s.py" % name)
    path.write_text("VALUE = %r\n" % name)
    return path


class LoadingTest(unittest.TestCase):
    def test_listed_lib_is_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = write_lib(Path(tmp), "pgconn")
            plugin = load_plugin(write_plugin(Path(tmp), {"shared_libs": ["pgconn"]}))
            self.assertEqual(plugin.shared_libs, [lib.resolve()])

    def test_no_key_means_no_libs(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(load_plugin(write_plugin(Path(tmp), {})).shared_libs, [])

    def test_unknown_lib_is_an_error_naming_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(SourceError, "missing"):
                load_plugin(write_plugin(Path(tmp), {"shared_libs": ["missing"]}))

    def test_must_be_a_list_of_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_lib(Path(tmp), "pgconn")
            with self.assertRaisesRegex(SourceError, "shared_libs"):
                load_plugin(write_plugin(Path(tmp), {"shared_libs": "pgconn"}))

    def test_a_name_with_a_path_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_lib(Path(tmp), "pgconn")
            with self.assertRaisesRegex(SourceError, "shared_libs"):
                load_plugin(write_plugin(Path(tmp), {"shared_libs": ["../lib/pgconn"]}))

    def test_a_lib_may_not_shadow_a_skill_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_lib(Path(tmp), "tool")
            with self.assertRaisesRegex(SourceError, "clashes"):
                load_plugin(write_plugin(Path(tmp), {"shared_libs": ["tool"]}))


class BuildTest(unittest.TestCase):
    def test_lib_lands_in_every_skill_with_scripts_on_every_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_lib(Path(tmp), "pgconn")
            plugin = load_plugin(write_plugin(Path(tmp), {"shared_libs": ["pgconn"]}))
            for target in load_targets(ROOT / "targets"):
                result = build(plugin, target, Path(tmp) / "dist")
                if not target.component("skills").emitted:
                    continue
                copies = sorted(p.relative_to(result.root).as_posix() for p in result.root.rglob("pgconn.py"))
                self.assertEqual(len(copies), 1, (target.id, copies))
                self.assertTrue(copies[0].endswith("own/scripts/pgconn.py"), (target.id, copies))
                self.assertIn("own/scripts/tool.py", [p.relative_to(result.root).as_posix()[-len("own/scripts/tool.py"):]
                                                      for p in result.root.rglob("tool.py")])

    def test_source_only_key_does_not_reach_the_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_lib(Path(tmp), "pgconn")
            plugin = load_plugin(write_plugin(Path(tmp), {"shared_libs": ["pgconn"]}))
            target = {t.id: t for t in load_targets(ROOT / "targets")}["claude-code"]
            result = build(plugin, target, Path(tmp) / "dist")
            manifest = json.loads((result.root / ".claude-plugin" / "plugin.json").read_text())
            self.assertNotIn("shared_libs", manifest)

    def test_plugins_without_the_key_build_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_lib(Path(tmp), "pgconn")
            plugin = load_plugin(write_plugin(Path(tmp), {}))
            target = {t.id: t for t in load_targets(ROOT / "targets")}["claude-code"]
            result = build(plugin, target, Path(tmp) / "dist")
            self.assertEqual(list(result.root.rglob("pgconn.py")), [])


if __name__ == "__main__":
    unittest.main()
