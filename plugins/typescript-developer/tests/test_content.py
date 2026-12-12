#!/usr/bin/env python3
"""Structure checks for the skill, its references, the agent and the command."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SKILL_DIR = PLUGIN / "skills" / "typescript-development"
REFERENCES = ("typescript.md", "node.md", "react.md", "nextjs.md", "vercel.md", "eve.md")
ITEM = re.compile(r"^- \*\*(.+?)\*\*")


def frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert match, "%s has no frontmatter" % path
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        if value and not line.startswith(" "):
            fields[key.strip()] = value.strip().strip('"')
    return fields


def items(path: Path) -> list:
    """Every bullet in the file, with the lines that continue it, joined into one line."""
    found, current = [], None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("- "):
            current = [line]
            found.append(current)
        elif current is not None and line.startswith("  ") and line.strip():
            current.append(line)
        else:
            current = None
    return [" ".join(part.strip() for part in item) for item in found]


class ReferencesTest(unittest.TestCase):
    def test_each_reference_is_a_checklist_with_what_why_and_check(self):
        for name in REFERENCES:
            with self.subTest(reference=name):
                path = SKILL_DIR / "references" / name
                self.assertTrue(path.is_file(), path)
                found = items(path)
                self.assertGreaterEqual(len(found), 15, "%s has too few practices" % name)
                for item in found:
                    self.assertIn(" Why: ", item, item[:80])
                    self.assertIn(" Check: ", item, item[:80])

    def test_every_bullet_is_a_checklist_item(self):
        for name in REFERENCES:
            with self.subTest(reference=name):
                found = items(SKILL_DIR / "references" / name)
                self.assertEqual([item[:80] for item in found if not ITEM.match(item)], [])

    def test_items_are_unique(self):
        for name in REFERENCES:
            with self.subTest(reference=name):
                heads = [ITEM.match(item).group(1) for item in items(SKILL_DIR / "references" / name)]
                self.assertEqual(len(heads), len(set(heads)))


class SkillTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = SKILL_DIR / "SKILL.md"
        self.text = self.path.read_text(encoding="utf-8")

    def test_frontmatter_is_spec_pure(self):
        fields = frontmatter(self.path)
        self.assertEqual(fields["name"], "typescript-development")
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertIn("Use when", fields["description"])

    def test_loads_only_the_references_stack_reports(self):
        self.assertIn("scripts/stack.py", self.text)
        self.assertIn("load only the references", self.text.lower())
        for name in REFERENCES:
            self.assertIn("references/%s" % name, self.text)

    def test_builds_test_first_and_verifies_with_the_repo_checks(self):
        self.assertIn("test-driven-development", self.text)
        self.assertIn("failing test", self.text)
        self.assertLess(len(self.text.splitlines()), 500)


class AgentTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = PLUGIN / "agents" / "typescript-developer.md"
        self.fields = frontmatter(self.path)
        self.body = self.path.read_text(encoding="utf-8").split("---", 2)[2]

    def test_pins_model_effort_and_tools(self):
        self.assertEqual(self.fields["name"], "typescript-developer")
        self.assertTrue(self.fields["model"].startswith("claude-"))
        self.assertIn(self.fields["effort"], ("low", "medium", "high", "xhigh", "max"))
        tools = {tool.strip() for tool in self.fields["tools"].split(",")}
        self.assertTrue({"Read", "Edit", "Write", "Bash"} <= tools, tools)

    def test_works_test_first_and_reports_what_it_ran(self):
        for phrase in ("failing test", "stack.py", "Changed:", "Verified:"):
            self.assertIn(phrase, self.body)

    def test_never_ships(self):
        limits = " ".join(self.body.lower().split())  # sentences wrap across lines
        for forbidden in ("push", "pull request", "ticket", "board"):
            self.assertRegex(limits, r"never[^.]*%s|do not[^.]*%s" % (forbidden, forbidden), forbidden)


class CommandTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = PLUGIN / "commands" / "implement.md"
        self.text = self.path.read_text(encoding="utf-8")

    def test_runs_the_skill(self):
        self.assertIn("`typescript-development` skill", self.text)
        self.assertIn("{{ARGS}}", self.text)

    def test_can_run_the_checks_stack_prints(self):
        allowed = frontmatter(self.path)["allowed_tools"].split()
        self.assertIn("Bash", allowed)  # npm, pnpm, yarn, bun, npx: whatever stack.py prints

    def test_refuses_the_default_branch(self):
        self.assertIn("git branch --show-current", self.text)
        self.assertIn("origin/", self.text)
        self.assertRegex(" ".join(self.text.split()), r"without (the|its) `origin/` prefix")
        self.assertRegex(self.text, r"default branch[^.]*stop|stop[^.]*default branch")


class PluginTest(unittest.TestCase):
    def test_shares_the_tdd_skill(self):
        meta = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["name"], "typescript-developer")
        self.assertIn("test-driven-development", meta.get("shared_skills", []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
