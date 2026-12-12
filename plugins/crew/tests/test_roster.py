#!/usr/bin/env python3
"""The per-repository crew roster: .claude/crew.json and roster.py (#229)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "crew-workflow" / "scripts"
ROSTER = SCRIPTS / "roster.py"
sys.path.insert(0, str(SCRIPTS))
import roster  # noqa: E402

ROLES = ["developer", "designer", "scrum-master", "qa", "devops", "code-reviewer"]


class RosterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        (self.repo / ".git").mkdir()
        self.config = self.repo / ".claude" / "crew.json"

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROSTER), *args, "--repo", str(self.repo)],
                              capture_output=True, text=True, check=False)

    def saved(self):
        return json.loads(self.config.read_text(encoding="utf-8"))

    def test_without_a_config_the_default_crew_applies(self):
        self.assertEqual(roster.effective(roster.load_members(), {}), {r: r for r in ROLES})
        result = self.cli("show")
        self.assertEqual(result.returncode, 0, result.stderr)
        for role in ROLES:
            self.assertIn("| %s | %s |" % (role, role), result.stdout)
        self.assertIsNone(roster.roster_line(self.repo))
        self.assertFalse(self.config.exists())

    def test_remove_member_takes_a_role_off(self):
        result = self.cli("remove", "designer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved(), {"roles": {"designer": "off"}})
        self.assertIn("| designer | off |", self.cli("show").stdout)
        self.assertIn("designer is off", roster.roster_line(self.repo))

    def test_any_role_can_be_removed_including_developer(self):
        for role in ROLES:
            self.assertEqual(self.cli("remove", role).returncode, 0, role)
        self.assertEqual(self.saved()["roles"], {r: "off" for r in ROLES})

    def test_add_member_replaces_a_role_and_names_its_commands(self):
        result = self.cli("add", "typescript-code-reviewer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved(), {"roles": {"code-reviewer": "typescript-code-reviewer"}})
        line = roster.roster_line(self.repo)
        self.assertIn("code-reviewer is typescript-code-reviewer", line)
        self.assertIn("/typescript-code-reviewer:review <PR> --post", line)
        self.assertIn("moves no cards", line)

    def test_adding_the_default_back_drops_the_role_from_the_config(self):
        self.cli("remove", "designer")
        self.cli("add", "typescript-code-reviewer")
        self.assertEqual(self.cli("add", "code-reviewer").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {"designer": "off"}})
        self.assertEqual(self.cli("add", "designer", "--role", "designer").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {}})
        self.assertIsNone(roster.roster_line(self.repo))

    def test_bad_requests_exit_1_and_change_nothing(self):
        self.cli("remove", "designer")
        before = self.config.read_text(encoding="utf-8")
        for args, why in ((("add", "notes"), "notes declares no crew role"),
                          (("add", "typescript-code-reviewer", "--role", "qa"), "fills code-reviewer, not qa"),
                          (("remove", "tester"), "no crew role 'tester'")):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(why, result.stderr)
                self.assertEqual(self.config.read_text(encoding="utf-8"), before)

    def test_a_malformed_config_is_never_overwritten_and_the_default_crew_applies(self):
        self.config.parent.mkdir()
        self.config.write_text("{not json", encoding="utf-8")
        result = self.cli("remove", "designer")
        self.assertEqual(result.returncode, 2)
        self.assertIn("could not be read", result.stderr)
        self.assertEqual(self.config.read_text(encoding="utf-8"), "{not json")
        line = roster.roster_line(self.repo)
        self.assertIn("could not be read", line)
        self.assertIn("default crew applies", line)

    def test_an_entry_naming_no_member_falls_back_to_the_default(self):
        self.config.parent.mkdir()
        self.config.write_text(json.dumps({"roles": {"qa": "notes", "designer": "off"}}), encoding="utf-8")
        members = roster.load_members()
        config, problems = roster.read_config(self.repo)
        self.assertEqual(roster.effective(members, config)["qa"], "qa")
        line = roster.roster_line(self.repo)
        self.assertIn("qa names notes", line)
        self.assertIn("designer is off", line)

    def test_step_command_follows_the_roster(self):
        members = roster.load_members()
        self.assertEqual(roster.step_command(members, {}, "qa", "verify"), "/qa:verify")
        self.assertIsNone(roster.step_command(members, {"qa": "off"}, "qa", "verify"))
        ts = {"code-reviewer": "typescript-code-reviewer"}
        self.assertEqual(roster.step_command(members, ts, "code-reviewer", "review"),
                         "/typescript-code-reviewer:review <PR> --post")

    def test_outside_a_repository_it_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(ROSTER), "show"], cwd=tmp, capture_output=True,
                                    text=True, check=False)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
