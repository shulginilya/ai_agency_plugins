#!/usr/bin/env python3
"""The crew diagram must follow the crew: roster from team.json, routing from the crew-workflow skill."""

from __future__ import annotations

import html
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import _helpers  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
CREW = ROOT / "integrations" / "crew"
SCRIPT = CREW / "team_diagram.py"
sys.path.insert(0, str(CREW))
import team_diagram as td  # noqa: E402


def generate(*args):
    with tempfile.TemporaryDirectory() as tmp:
        result = subprocess.run([sys.executable, str(SCRIPT), "--out", tmp, *args], capture_output=True, text=True,
                                check=False)
        drawio = Path(tmp) / "team.drawio"
        return result, drawio.read_text(encoding="utf-8") if drawio.is_file() else ""


class InSyncTest(unittest.TestCase):
    def test_the_repo_crew_has_no_drift_and_only_the_captain_leads(self):
        result, drawio = generate("--strict")
        self.assertEqual(result.returncode, 0, "fix team.json or the crew-workflow skill:\n" + result.stderr)
        self.assertIn("Crew workflow", drawio)
        self.assertNotIn("delivery contract", drawio)
        team = json.loads((CREW / "team.json").read_text(encoding="utf-8"))
        for p in team["crew"].values():
            self.assertIn(p["role"], drawio)

    def test_the_crew_is_the_crew_keys_of_team_json(self):
        team = json.loads((CREW / "team.json").read_text(encoding="utf-8"))
        self.assertEqual(td.crew_plugin_names(CREW / "team.json"), list(team["crew"]))

    def test_team_json_has_only_the_captain_above_the_crew(self):
        team = json.loads((CREW / "team.json").read_text(encoding="utf-8"))
        self.assertEqual([lead["id"] for lead in team["leads"]], ["captain"])
        roles = {"captain"} | set(team["crew"])
        self.assertLessEqual(set(team["raci"]["columns"]), roles)
        self.assertLessEqual(set(team["scenario"]["lanes"]), roles)
        self.assertLessEqual({s["lane"] for s in team["scenario"]["steps"]}, roles)
        for row in team["raci"]["rows"]:
            self.assertLessEqual(set(row) - {"activity"}, roles, row["activity"])


class SessionRulesTest(unittest.TestCase):
    def setUp(self):
        td.warnings.clear()

    def test_a_skill_without_session_rules_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill = Path(tmp) / "SKILL.md"
            skill.write_text(RoutingTest.SKILL.replace("## Routing", "## Session rules\n\n1. Plain rule.\n\n## Routing"),
                             encoding="utf-8")
            with mock.patch.object(td, "CREW_SKILL", skill):
                model = td.load(CREW / "team.json")
        self.assertEqual(model["rules"], [])
        self.assertTrue(any("Rules for every session" in w for w in td.warnings), td.warnings)

    def test_every_session_rule_of_the_real_skill_is_drawn(self):
        rules = td.session_rules(td.CREW_SKILL)
        self.assertTrue(rules)
        _, drawio = generate("--strict")
        for rule in rules:
            self.assertIn(html.escape(html.escape(rule, quote=True), quote=True), drawio)


class RoutingTest(unittest.TestCase):
    SKILL = ("# Crew workflow\n\n## Routing\n\n"
             "- Feature, ticket or change: `/developer:implement`. Build it test-first.\n"
             "- Code review: after `/developer:ship`, `/code-reviewer:review <PR>` reads the PR.\n\n"
             "## Who moves which card\n\n- Not routing: `/qa:verify`.\n")

    def test_routing_comes_from_the_skills_routing_section_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "SKILL.md"
            path.write_text(self.SKILL, encoding="utf-8")
            routes = td.routing(path)
        self.assertEqual(routes["developer"], ["Feature, ticket or change", "Code review"])
        self.assertEqual(routes["code-reviewer"], ["Code review"])
        self.assertNotIn("qa", routes)

    def test_every_crew_role_is_routed_by_the_real_skill(self):
        routes = td.routing(td.CREW_SKILL)
        team = json.loads((CREW / "team.json").read_text(encoding="utf-8"))
        for name in team["crew"]:
            self.assertTrue(routes.get(name), f"crew-workflow routes no work to {name}")


class CaptainPluginRoutingTest(unittest.TestCase):
    """A Captain plugin the crew uses when installed (typescript-developer, #240)."""

    def setUp(self):
        td.warnings.clear()

    def test_the_real_skill_routes_the_typescript_stack(self):
        routes = td.routing(td.CREW_SKILL)
        self.assertEqual(routes.get("typescript-developer"), ["TypeScript stack"])
        self.assertNotIn("TypeScript stack", routes["developer"])

    def test_the_model_marks_routed_captain_plugins(self):
        model = td.load(CREW / "team.json")
        self.assertIn("typescript-developer", model["captain_only"])
        self.assertEqual(model["captain_routed"], {"typescript-developer": ["TypeScript stack"]})
        self.assertEqual(td.warnings, [])

    def test_the_diagram_no_longer_says_no_work_goes_to_it(self):
        result, drawio = generate("--strict")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("routes no ticket work to them.", drawio)
        self.assertIn("typescript-developer (when installed: TypeScript stack)", drawio)

    def test_a_routed_command_the_captain_plugin_lacks_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill = Path(tmp) / "SKILL.md"
            skill.write_text(RoutingTest.SKILL.replace(
                "## Who moves", "- TypeScript stack: `/typescript-developer:nowhere`.\n\n## Who moves"),
                encoding="utf-8")
            with mock.patch.object(td, "CREW_SKILL", skill):
                td.load(CREW / "team.json")
        self.assertTrue(any("/typescript-developer:nowhere" in w for w in td.warnings), td.warnings)


if __name__ == "__main__":
    unittest.main()
