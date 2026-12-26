#!/usr/bin/env python3
"""The postgres plugin ships the layer and works on its own, with no other plugin and no repository (#253)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
ROOT = PLUGIN.parent.parent
sys.path.insert(0, str(ROOT))

from tools.apkit.build import build  # noqa: E402
from tools.apkit.model import load_plugin  # noqa: E402
from tools.apkit.targets import load_targets  # noqa: E402

OTHER_PLUGINS = ("memory", "notes", "crew", "developer")


class ManifestTests(unittest.TestCase):
    def test_it_borrows_the_layer_and_names_no_other_plugin(self):
        manifest = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["shared_skills"], ["postgres-layer", "project-env", "registry"])
        for path in [PLUGIN / "plugin.json", PLUGIN / "README.md", *PLUGIN.glob("commands/*.md")]:
            text = path.read_text(encoding="utf-8")
            for other in OTHER_PLUGINS:
                self.assertNotIn("/%s:" % other, text, path.name)

    def test_setup_applies_the_registry_after_the_connection(self):
        text = (PLUGIN / "commands" / "setup.md").read_text(encoding="utf-8")
        setup = text.index("pg_setup.py")
        migrate = text.index('pgmigrate.py" --schema registry --migrations "{{PLUGIN_ROOT}}/skills/registry/migrations"')
        self.assertLess(setup, migrate)
        start = text.index("- Exit 0:")
        exit_zero = text[start:text.index("\n- ", start)]
        self.assertIn("pgmigrate.py", exit_zero)
        self.assertIn('"Not done"', exit_zero)
        self.assertIn("stop", exit_zero)

    def test_the_terminal_route_comes_back_for_the_registry(self):
        text = " ".join((PLUGIN / "commands" / "setup.md").read_text(encoding="utf-8").split())
        start = text.index("When it stops because it needs the connection string")
        route = text[start:text.index(" - ", start)]
        self.assertIn("run `/postgres:setup` again", route)
        self.assertIn("registry", route)

    def test_the_command_never_routes_through_a_settings_file(self):
        text = (PLUGIN / "commands" / "setup.md").read_text(encoding="utf-8")
        self.assertIn("outside", text)
        self.assertIn("never suggest creating or editing a Claude settings file", " ".join(text.split()))

    def test_the_seed_command_runs_the_seed_and_reports_it(self):
        path = PLUGIN / "commands" / "seed.md"
        self.assertTrue(path.is_file(), "commands/seed.md is missing")
        text = path.read_text(encoding="utf-8")
        self.assertIn('python "{{PLUGIN_ROOT}}/skills/registry/scripts/seed.py"', text)
        self.assertIn("/postgres:setup", text)

    def test_export_never_gets_past_a_refusal(self):
        text = " ".join((PLUGIN / "commands" / "export.md").read_text(encoding="utf-8").split())
        self.assertIn('python "{{PLUGIN_ROOT}}/skills/registry/scripts/transfer.py" export', text)
        self.assertIn("Never delete, move or overwrite a file", text)

    def test_export_and_import_run_on_the_same_model(self):
        for name in ("export", "import"):
            self.assertIn("\nmodel: sonnet\n", (PLUGIN / "commands" / (name + ".md")).read_text(encoding="utf-8"), name)

    def test_import_previews_and_waits_for_a_yes_before_it_writes(self):
        text = " ".join((PLUGIN / "commands" / "import.md").read_text(encoding="utf-8").split())
        preview = text.index('python "{{PLUGIN_ROOT}}/skills/registry/scripts/transfer.py" import <file>')
        self.assertIn("Never add `--approved` to this run", text)
        self.assertIn("When your tool cut the output, get the rest and show it before you ask; if you cannot, "
                      "say so and stop.", text)
        self.assertLess(preview, text.index("Wait for the answer"))
        self.assertLess(text.index("Wait for the answer"), text.index("Only after a yes"))
        self.assertLess(text.index("Only after a yes"), text.index("with `--approved <code>`"))


class AloneTests(unittest.TestCase):
    def test_the_built_bundle_works_copied_alone(self):
        target = {t.id: t for t in load_targets(ROOT / "targets")}["claude-code"]
        with tempfile.TemporaryDirectory() as tmp:
            build(load_plugin(PLUGIN), target, Path(tmp) / "dist")
            alone = Path(tmp) / "alone" / "postgres"
            shutil.copytree(str(Path(tmp) / "dist" / "claude-code" / "postgres"), str(alone))
            scripts = alone / "skills" / "postgres-layer" / "scripts"
            for name in ("pgconfig.py", "pg_setup.py", "pgmigrate.py", "jsonschema_lite.py", "requirements.txt"):
                self.assertTrue((scripts / name).is_file(), name)
            self.assertTrue((alone / "skills" / "project-env" / "scripts" / "envfile.py").is_file())
            registry = alone / "skills" / "registry"
            for name in ("SKILL.md", "scripts/registry.py", "scripts/seed.py", "scripts/transfer.py",
                         "schemas/export.json", "migrations/0001_registry.sql", "schemas/skill.json",
                         "schemas/agent.json", "schemas/role.json", "schemas/crew.json"):
                self.assertTrue((registry / name).is_file(), name)
            record = Path(tmp) / "skill.json"
            record.write_text(json.dumps({"name": "pdf-tools", "description": "PDFs."}), encoding="utf-8")
            done = subprocess.run([sys.executable, "-I", str(registry / "scripts" / "registry.py"), "check", "skill",
                                   str(record)], capture_output=True, text=True, cwd=str(alone), timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            done = subprocess.run([sys.executable, "-I", str(registry / "scripts" / "seed.py")], capture_output=True,
                                  text=True, cwd=tmp, timeout=60)
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertIn("not inside the ai_agency_plugins repository", done.stdout)
            done = subprocess.run([sys.executable, "-I", str(registry / "scripts" / "transfer.py"), "import",
                                   str(record)], capture_output=True, text=True, cwd=tmp, timeout=60)
            self.assertEqual((done.returncode, done.stderr), (1, ""))
            self.assertIn("/format_version: required", done.stdout)
            done = subprocess.run([sys.executable, "-I", str(alone / "mcp" / "server.py")], capture_output=True,
                                  text=True, cwd=tmp, timeout=60, input='{"id": 1, "method": "tools/list"}\n')
            self.assertIn('"readOnlyHint": true', done.stdout, done.stderr)
            for script in ("pg_setup.py", "pgmigrate.py"):
                done = subprocess.run([sys.executable, str(scripts / script), "--help"], capture_output=True,
                                      text=True, cwd=str(alone), timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr)
            probe = ("import sys; sys.path.insert(0, %r); import pgconfig, pgmigrate, jsonschema_lite; "
                     "print(pgconfig.__file__)" % str(scripts))
            done = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True,
                                  cwd=str(alone), timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(Path(done.stdout.strip()).resolve().parent, scripts.resolve())


if __name__ == "__main__":
    unittest.main(verbosity=2)
