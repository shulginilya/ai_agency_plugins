#!/usr/bin/env python3
"""Smoke tests: what the review command pre-approves, and how its passes run."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
COMMAND = PLUGIN / "commands" / "review.md"
SKILL = PLUGIN.parent / "_shared" / "skills" / "typescript-review" / "SKILL.md"
README = PLUGIN / "README.md"
SCRIPTS = "{{PLUGIN_ROOT}}/skills/typescript-review/scripts/"
READS = {
    "git status --porcelain",
    "git branch --show-current",
    "git rev-parse *",
    "git merge-base *",
    "git ls-files *",
    "gh pr view *",
    "gh repo view *",
    "gh api user --jq .login",
}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def between(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return flat(text[begin : text.index(end, begin)])


def allowed() -> list:
    line = re.search(r"^allowed_tools: (.+)$", read(COMMAND), re.M).group(1)
    return re.findall(r"\w+(?:\([^)]*\))?", line.replace("{{PLUGIN_ROOT}}", "ROOT"))


def bash_patterns() -> list:
    return [
        re.sub(r":\*$", " *", t[5:-1].replace("ROOT", "{{PLUGIN_ROOT}}"))
        for t in allowed()
        if t.startswith("Bash(")
    ]


def pre_approved(command: str) -> bool:
    return any(
        re.fullmatch(".*".join(map(re.escape, p.split("*"))), command) for p in bash_patterns()
    )


class PermissionTests(unittest.TestCase):
    def test_no_rule_opens_the_whole_shell_or_a_whole_program(self):
        for rule in ("Bash", "Bash(*)", "Bash(git:*)", "Bash(gh:*)", "Bash(python:*)"):
            self.assertNotIn(rule, allowed())

    def test_every_script_a_step_calls_is_pre_approved_as_spelled(self):
        calls = re.findall(r"`(python \{\{PLUGIN_ROOT\}\}/[^`]+)`", read(COMMAND))
        names = {re.search(r"(\w+)\.py", c).group(1) for c in calls}
        self.assertEqual(names, {"pr_scope", "repo_guard", "ts_scope", "review_report", "board"})
        for call in calls:
            # board.py moves a card on the board: a write, so it asks like posting the review does
            self.assertEqual(pre_approved(call), "/board.py " not in call, call)

    def test_the_bash_rules_are_the_three_scripts_and_the_reads(self):
        scripts = {
            "python %s%s.py *" % (SCRIPTS, name)
            for name in ("repo_guard", "ts_scope", "review_report")
        }
        scope = "python {{PLUGIN_ROOT}}/skills/review-rounds/scripts/pr_scope.py *"  # reads the PR through gh
        self.assertEqual(set(bash_patterns()), scripts | READS | {scope})

    def test_nothing_that_changes_things_or_runs_the_repo_is_pre_approved(self):
        for command in (
            "git fetch origin main",
            "git checkout main",
            "git push origin main",
            "git commit -m x",
            "gh pr checkout 5",
            "gh pr review 5 --comment --body-file r.md",
            "gh pr merge 5",
            "gh api user --jq .login -X PATCH",
            "npm ci",
            "npm test",
            "python -c pass",
            "python scripts/anything.py",
        ):
            self.assertFalse(pre_approved(command), command)


class SmallChangeTests(unittest.TestCase):
    def test_the_command_and_the_skill_state_the_same_rule(self):
        step = between(read(COMMAND), "\n4. ", "\n5. ")
        section = between(read(SKILL), "## 4. The passes", "## 5.")
        for text in (step, section):
            self.assertIn("small change", text)
            self.assertIn("yourself", text)
        self.assertIn("a few files, under about 200 changed lines", section)
        self.assertIn("a few files, under about 200 changed lines", step)


class NoSubstitutionTests(unittest.TestCase):
    def test_no_instruction_asks_for_a_command_that_must_prompt(self):
        # Claude Code cannot check `$(...)` before it runs, so even a read asks.
        for path in sorted(PLUGIN.rglob("*.md")):
            with self.subTest(path=path.name):
                self.assertNotIn("$(", read(path))


class QuotedCommandTests(unittest.TestCase):
    # Read-only to Claude Code without a rule, checked by running it.
    BUILT_IN = {"git diff --name-only <that commit>", "git config user.email"}
    # These change things or reach out, so they are meant to ask.
    ASKS = {
        "git fetch origin <baseRefName>",
        "gh pr checkout <N>",
        "git checkout <branch>",
        "gh pr review <N> --comment --body-file <review.md>",
        "gh pr review <N> --comment --body-file review.md",
    }

    def test_every_quoted_git_or_gh_command_is_a_known_case(self):
        for path in (
            COMMAND,
            SKILL,
            PLUGIN / "agents" / "typescript-reviewer.md",
            SKILL.parent / "references" / "node-best-practices.md",
        ):
            text = re.sub(r"^```.*?^```", "", read(path), flags=re.S | re.M)
            for quoted in re.findall(r"`([^`]+)`", text):
                command = flat(quoted)
                if not re.match(r"(git|gh) ", command):
                    continue
                with self.subTest(path=path.name, command=command):
                    self.assertTrue(
                        pre_approved(command) or command in self.BUILT_IN | self.ASKS
                    )

    def test_no_script_output_is_redirected(self):
        for path in (COMMAND, SKILL):
            with self.subTest(path=path.name):
                self.assertNotRegex(read(path), r"\.py[^\n`]* > ")


class ReadmeTests(unittest.TestCase):
    def test_the_readme_says_what_a_review_asks_permission_for(self):
        text = flat(read(README))
        self.assertIn("## What it asks permission for", read(README))
        for word in ("pre-approves", "install", "checkout", "post"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
