#!/usr/bin/env python3
"""Installing must land files where the harness looks, and never clobber config."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _helpers  # noqa: F401
from tools.apkit import cli, install
from tools.apkit.build import build
from tools.apkit.model import load_plugin
from tools.apkit.targets import load_targets

ROOT = Path(__file__).resolve().parent.parent


class InstallTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.dist = base / "dist"
        self.project = base / "project"
        self.project.mkdir()
        self.plugin = load_plugin(ROOT / "plugins" / "scrum-master")
        self.targets = {t.id: t for t in load_targets(ROOT / "targets")}

    def bundle(self, target_id: str) -> Path:
        return build(self.plugin, self.targets[target_id], self.dist).root

    def install(self, target_id: str, scope: str = "project"):
        target = self.targets[target_id]
        actions = install.plan(
            target, self.plugin.name, self.bundle(target_id), scope, self.project
        )
        install.apply(actions)
        return actions


class ProjectScopeTest(InstallTestCase):
    def test_generic_target_lands_in_dot_agents(self):
        self.install("agents")
        skill = self.project / ".agents" / "skills" / "backlog-refinement" / "SKILL.md"
        self.assertTrue(skill.is_file())
        self.assertTrue(
            (self.project / ".agents" / "skills" / "story-splitter" / "SKILL.md").is_file()
        )

    def test_cursor_project_install_covers_skills_commands_and_mcp(self):
        self.install("cursor")
        self.assertTrue((self.project / ".cursor" / "skills" / "backlog-refinement").is_dir())
        self.assertTrue((self.project / ".cursor" / "commands" / "refine.md").is_file())
        config = json.loads((self.project / ".cursor" / "mcp.json").read_text())
        self.assertIn("scrum-master", config["mcpServers"])

    def test_claude_project_install_places_bare_skill_directories(self):
        self.install("claude-code")
        self.assertTrue((self.project / ".claude" / "skills" / "sprint-planning" / "SKILL.md").is_file())
        self.assertTrue((self.project / ".claude" / "commands" / "refine.md").is_file())

    def test_reinstall_is_idempotent(self):
        self.install("agents")
        first = sorted(p.name for p in (self.project / ".agents" / "skills").iterdir())
        self.install("agents")
        second = sorted(p.name for p in (self.project / ".agents" / "skills").iterdir())
        self.assertEqual(first, second)


class MergeJsonTest(InstallTestCase):
    def test_existing_config_keys_survive_and_are_backed_up(self):
        config_path = self.project / ".cursor" / "mcp.json"
        config_path.parent.mkdir(parents=True)
        config_path.write_text(
            json.dumps({"mcpServers": {"existing": {"command": "keep-me"}}, "other": True})
        )

        self.install("cursor")

        merged = json.loads(config_path.read_text())
        self.assertEqual(merged["mcpServers"]["existing"]["command"], "keep-me")
        self.assertIn("scrum-master", merged["mcpServers"])
        self.assertTrue(merged["other"])
        self.assertTrue(config_path.with_suffix(".json.apkit.bak").is_file())

    def test_malformed_config_is_refused_not_overwritten(self):
        config_path = self.project / ".cursor" / "mcp.json"
        config_path.parent.mkdir(parents=True)
        config_path.write_text("{ this is not json")
        with self.assertRaises(install.InstallError):
            self.install("cursor")
        self.assertEqual(config_path.read_text(), "{ this is not json")


class PlanTest(InstallTestCase):
    def test_dry_run_writes_nothing(self):
        target = self.targets["agents"]
        actions = install.plan(
            target, self.plugin.name, self.bundle("agents"), "project", self.project
        )
        install.apply(actions, dry_run=True)
        self.assertFalse((self.project / ".agents").exists())

    def test_unknown_scope_is_rejected_with_the_available_ones(self):
        with self.assertRaises(install.InstallError) as caught:
            install.plan(
                self.targets["agents"], "scrum-master", self.bundle("agents"), "nope", self.project
            )
        self.assertIn("user", str(caught.exception))

    def test_user_scope_destinations_are_absolute(self):
        actions = install.plan(
            self.targets["codex"], "scrum-master", self.bundle("codex"), "user", self.project
        )
        self.assertTrue(actions)
        for action in actions:
            self.assertTrue(action.dest.is_absolute())
            self.assertNotIn("~", str(action.dest))


class LedgerTest(InstallTestCase):
    def test_uninstall_keeps_what_another_installed_plugin_shares(self):
        target = self.targets["cursor"]
        for name in ("developer", "typescript-developer"):
            self.plugin = load_plugin(ROOT / "plugins" / name)
            actions = self.install("cursor")
            install.record(self.project, name, target.id, "project", actions)
        commands, skills = self.project / ".cursor" / "commands", self.project / ".cursor" / "skills"
        removed = install.uninstall(self.project, "typescript-developer")
        self.assertTrue((commands / "ship.md").is_file())
        self.assertTrue((skills / "ship-change" / "SKILL.md").is_file())
        self.assertFalse((skills / "typescript-development").exists())
        self.assertTrue(any("ship.md" in r and "kept" in r and "reinstall developer" in r for r in removed), removed)
        install.uninstall(self.project, "developer")
        self.assertFalse((commands / "ship.md").exists())
        self.assertFalse((skills / "ship-change").exists())

    def test_uninstall_removes_what_install_recorded(self):
        ledger_root = self.project
        actions = self.install("agents")
        install.record(ledger_root, "scrum-master", "agents", "project", actions)

        skills = self.project / ".agents" / "skills"
        self.assertTrue(any(skills.iterdir()))

        removed = install.uninstall(ledger_root, "scrum-master")
        self.assertTrue(removed)
        self.assertFalse(any(skills.iterdir()))
        self.assertEqual(install.read_ledger(ledger_root)["installs"], [])


class PluginsRootTest(InstallTestCase):
    """#259: install records this repository's root, so installed plugins read its .env."""

    LEDGER = ROOT / install.LEDGER_NAME

    def setUp(self):
        super().setUp()
        self.config = Path(self._tmp.name) / "config"
        self.pointer = self.config / "ai-agency" / "plugins-repo.json"
        self.output = ""

    def run_install(self, *extra, **env):
        self.bundle("agents")
        argv = ["install", "scrum-master", "--target", "agents", "--scope", "project", "--into", str(self.project),
                "--dist-dir", str(self.dist), *extra]
        environ = {k: v for k, v in os.environ.items() if k != "AI_AGENCY_PLUGINS_DIR"}
        environ.update(XDG_CONFIG_HOME=str(self.config), **env)
        out = io.StringIO()
        with mock.patch.dict(os.environ, environ, clear=True), mock.patch.object(install, "record"), \
                contextlib.redirect_stdout(out):
            code = cli.main(argv)
        self.output = out.getvalue()
        self.assertEqual(code, 0, self.output)
        return self.pointer

    def recorded(self):
        return json.loads(self.pointer.read_text(encoding="utf-8"))["root"]

    def test_install_records_the_repository_root(self):
        self.run_install()
        self.assertEqual(self.recorded(), str(ROOT.resolve()))
        self.assertIn(str(ROOT.resolve() / ".env"), self.output)

    def test_a_dry_run_records_nothing(self):
        self.assertFalse(self.run_install("--dry-run").exists())

    def test_the_tests_leave_this_checkouts_ledger_alone(self):
        """Review #260 round 1: cmd_install records every install in the checkout's .apkit.local.json."""
        before = self.LEDGER.read_bytes() if self.LEDGER.exists() else None
        self.run_install()
        self.assertEqual(self.LEDGER.read_bytes() if self.LEDGER.exists() else None, before)

    def test_a_pointer_that_cannot_be_written_is_a_warning_not_a_failed_install(self):
        """Review #260 round 1: the plugin is installed by then, so install still succeeds and says why."""
        self.config.mkdir()
        (self.config / "ai-agency").write_text("a file where the folder should be", encoding="utf-8")
        self.run_install()
        self.assertIn("could not record", self.output)
        self.assertIn("AI_AGENCY_PLUGINS_DIR", self.output)

    def test_an_existing_recorded_folder_is_kept_unless_asked(self):
        """Review #260 round 1: installing from a throwaway worktree must not repoint every plugin."""
        other = Path(self._tmp.name) / "main-checkout"
        other.mkdir()
        self.pointer.parent.mkdir(parents=True)
        self.pointer.write_text(json.dumps({"root": str(other)}), encoding="utf-8")
        self.run_install()
        self.assertEqual(self.recorded(), str(other))
        self.assertIn("--record-root", self.output)
        self.assertIn(str(other / ".env"), self.output)
        self.run_install("--record-root")
        self.assertEqual(self.recorded(), str(ROOT.resolve()))

    def test_a_recorded_folder_that_is_gone_is_replaced(self):
        self.pointer.parent.mkdir(parents=True)
        self.pointer.write_text(json.dumps({"root": str(Path(self._tmp.name) / "gone")}), encoding="utf-8")
        self.run_install()
        self.assertEqual(self.recorded(), str(ROOT.resolve()))

    def test_the_message_names_the_env_file_the_plugins_will_read(self):
        """Review #260 round 1: AI_AGENCY_PLUGINS_DIR wins over the recorded folder, so the message says so."""
        named = Path(self._tmp.name) / "named"
        named.mkdir()
        self.run_install(AI_AGENCY_PLUGINS_DIR=str(named))
        self.assertIn(str(named / ".env"), self.output)
        self.assertNotIn(str(ROOT.resolve() / ".env"), self.output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
