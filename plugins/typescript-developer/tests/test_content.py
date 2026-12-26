#!/usr/bin/env python3
"""Structure checks for the skill, its references, the agent and the command."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SKILL_DIR = PLUGIN.parent / "_shared" / "skills" / "typescript-development"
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


AREAS = ("Node.js", "TypeScript", "React", "Next.js", "Vercel", "eve")


def section_rows(path: Path) -> dict:
    """Table rows (not the header or divider) under each `## ` heading."""
    rows, current = {}, None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            rows[current] = []
        elif current and line.startswith("|") and not re.match(r"^\|\s*-", line):
            rows[current].append([cell.strip() for cell in line.strip("|").split("|")])
    return {name: found for name, found in rows.items() if found}


class DebuggingSkillTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = PLUGIN.parent / "_shared" / "skills" / "typescript-debugging"
        self.text = (self.dir / "SKILL.md").read_text(encoding="utf-8")

    def test_frontmatter_is_spec_pure(self):
        fields = frontmatter(self.dir / "SKILL.md")
        self.assertEqual(fields["name"], "typescript-debugging")
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertIn("Use when", fields["description"])
        self.assertLess(len(self.text.splitlines()), 500)

    def test_reads_the_stack_reproduces_and_proves(self):
        for phrase in ("stack.py", "scripts/repro.py", "--times", "references/bug-classes.md",
                       "scripts/suppression.py", "Root cause:", "Leading hypothesis:", "Next probe:",
                       "test-driven-development"):
            self.assertIn(phrase, self.text)

    def test_bug_classes_cover_every_area(self):
        rows = section_rows(self.dir / "references" / "bug-classes.md")
        self.assertEqual(list(rows), list(AREAS))
        for area, found in rows.items():
            with self.subTest(area=area):
                header, found = found[0], found[1:]
                self.assertEqual(header, ["Symptom", "Mechanism", "First probe"])
                self.assertGreaterEqual(len(found), 4)
                for row in found:
                    self.assertEqual(len(row), 3, row)
                    self.assertTrue(all(row), row)
                    # diagnose changes no file in the repository, so no first probe may need an edit
                    self.assertNotRegex(row[2], r"\b(?:Add|Log|Replace|replace)\b|in a test\b", row[2])

    def test_diagnose_steps_need_no_edit(self):
        flat = " ".join(self.text.split())
        for edit in ("log the value", "Undo every log line", "temporary assert"):
            self.assertNotIn(edit, flat)


class RefactoringSkillTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = PLUGIN.parent / "_shared" / "skills" / "typescript-refactoring"
        self.text = (self.dir / "SKILL.md").read_text(encoding="utf-8")

    def test_frontmatter_is_spec_pure(self):
        fields = frontmatter(self.dir / "SKILL.md")
        self.assertEqual(fields["name"], "typescript-refactoring")
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertIn("Use when", fields["description"])
        self.assertLess(len(self.text.splitlines()), 500)

    def test_pins_finds_callers_and_moves_in_green_steps(self):
        for phrase in ("stack.py", "scripts/callers.py", "characterization", "typecheck",
                       "references/refactoring-moves.md", "Behaviour:"):
            self.assertIn(phrase, self.text)

    def test_moves_are_a_checklist(self):
        found = items(self.dir / "references" / "refactoring-moves.md")
        self.assertGreaterEqual(len(found), 10)
        for item in found:
            self.assertTrue(ITEM.match(item), item[:80])
            self.assertIn(" Check: ", item, item[:80])


class DebugCommandsTest(unittest.TestCase):
    def command(self, name):
        path = PLUGIN / "commands" / ("%s.md" % name)
        return frontmatter(path), " ".join(path.read_text(encoding="utf-8").split())

    def test_diagnose_reads_and_never_edits(self):
        fields, text = self.command("diagnose")
        self.assertIn("Change no file in the repository", text)
        self.assertIn("outside the repository", text)
        self.assertIn("the fix's two-way proof", text)
        self.assertIn("`typescript-debugging` skill", text)
        self.assertIn("{{ARGS}}", text)
        self.assertNotIn("Edit", fields["allowed_tools"].split())
        self.assertNotIn("Write", fields["allowed_tools"].split())
        for phrase in ("stack.py", "repro.py", "bug-classes.md", "Leading hypothesis"):
            self.assertIn(phrase, text)

    def test_fix_needs_a_proved_cause_and_a_red_test_first(self):
        fields, text = self.command("fix")
        self.assertIn("`typescript-debugging` skill", text)
        self.assertRegex(text, r"no proved cause[^.]*stop|stop[^.]*no proved cause|without a proved cause[^.]*stop")
        for phrase in ("tdd.py", "--expect red", "two-way proof", "stack.py", "Sweep", "suppression.py"):
            self.assertIn(phrase, text)
        self.assertIn("Edit", fields["allowed_tools"].split())

    def test_refactor_runs_the_refactoring_skill(self):
        fields, text = self.command("refactor")
        self.assertIn("`typescript-refactoring` skill", text)
        for phrase in ("callers.py", "stack.py", "typecheck", "behaviour"):
            self.assertIn(phrase, text)
        self.assertIn("Edit", fields["allowed_tools"].split())

    def test_editing_commands_refuse_the_default_branch(self):
        for name in ("fix", "refactor"):
            with self.subTest(command=name):
                _, text = self.command(name)
                self.assertIn("git branch --show-current", text)
                self.assertIn("without the `origin/` prefix", text)
                self.assertRegex(text, r"default branch[^.]*stop|stop[^.]*default branch")

    def test_every_command_refuses_to_ship(self):
        for name in ("diagnose", "fix", "refactor"):
            with self.subTest(command=name):
                _, text = self.command(name)
                self.assertRegex(text.lower(), r"never[^.]*push[^.]*pull request[^.]*ticket[^.]*board")


class HookManifestTest(unittest.TestCase):
    def test_runs_the_suppression_check_after_each_edit(self):
        data = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        entry = data["hooks"]["PostToolUse"][0]
        self.assertEqual(entry["matcher"], "Write|Edit")
        self.assertIn("scripts/suppression_check.py", entry["hooks"][0]["command"])
        self.assertTrue((PLUGIN / "scripts" / "suppression_check.py").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
