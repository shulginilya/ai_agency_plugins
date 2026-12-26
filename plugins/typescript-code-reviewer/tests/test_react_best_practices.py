#!/usr/bin/env python3
"""Smoke tests for the React best practices reference (react.dev and Testing Library) and how the review reaches it."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REVIEW = PLUGIN.parent / "_shared" / "skills" / "typescript-review"
REFERENCE = REVIEW / "references" / "react-best-practices.md"
REACT = REVIEW / "references" / "react.md"
SKILL = REVIEW / "SKILL.md"
AGENT = PLUGIN / "agents" / "typescript-reviewer.md"
README = PLUGIN / "README.md"
RULES = "How a practice becomes a finding"
NOT_FINDINGS = "Not findings"
TESTING = "Testing"
ACTIONS = "Actions, optimistic state and `use`"
BULLET = re.compile(r"^\s*([-*+]|\d+\.)\s")
SOURCE = re.compile(r"\]\(https://(react\.dev|testing-library\.com/docs)/[^)\s]+\)")
TESTS_ROUTING = re.compile(r"tests pass[^.]*Testing section[^.]*`react` files", re.S)

# One phrase per check, found in that check only, so dropping a check fails the test.
CHECKS = {
    "Purity and immutability": ("A new value on every render.", "A side effect during render.",
                                "Render writing to something outside it.",
                                "Changing a value React or a hook handed over."),
    "Calling components and hooks": ("A component called as a function.", "A hook inside a callback or `try`.",
                                     "A hook chosen at run time."),
    "Effects that are not needed": ("State reset in an effect when the entity changes.",
                                    "A parent told through an effect.", "A chain of effects.",
                                    "An external store copied into state.", "`setState` during render with no guard."),
    ACTIONS: ("An expected failure thrown from an action.", "An action dispatched outside a Transition.",
              "Action arguments in the wrong order.", "An optimistic update outside an Action.",
              "A failed optimistic change with no message.", "A success that never updates the base value.",
              "An absolute optimistic value for a relative change.", "A promise created during render.",
              "`use` inside `try`/`catch`."),
    TESTING: ("An async query or interaction not awaited.", "A `waitFor` that cannot wait.",
              "Absence asserted too early.", "An update outside `act`.", "An event on a detached container.",
              "`fireEvent` doing what a user cannot.", "A query that can match another element.",
              "No cleanup between tests.", "Removed `react-dom/test-utils` APIs."),
}

# Checks react.md already carried, with the react.dev page that now backs each.
BACKED = {
    "Rules of hooks.": "https://react.dev/reference/rules/rules-of-hooks",
    "Effect dependencies.": "https://react.dev/reference/eslint-plugin-react-hooks",
    "Async races.": "https://react.dev/learn/you-might-not-need-an-effect#fetching-data",
    "An action modelled as state plus an effect.":
        "https://react.dev/learn/you-might-not-need-an-effect#sending-a-post-request",
    "App-wide setup in a component effect.":
        "https://react.dev/learn/you-might-not-need-an-effect#initializing-the-application",
    "**Mutation.**": "https://react.dev/reference/rules/components-and-hooks-must-be-pure#props-and-state-are-immutable",
    "Props copied into state.":
        "https://react.dev/learn/you-might-not-need-an-effect#updating-state-based-on-props-or-state",
}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def sections(text: str) -> dict:
    out = {}
    for chunk in text.split("\n## ")[1:]:
        title, _, body = chunk.partition("\n")
        out[title.strip()] = body
    return out


def items(body: str) -> list:
    return [line for line in body.splitlines() if BULLET.match(line)]


def checks(text: str) -> list:
    return [line for title, body in sections(text).items() if title not in (RULES, NOT_FINDINGS)
            for line in items(body)]


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.text = read(REFERENCE)

    def test_both_sources_and_their_licenses_are_credited_up_front(self):
        intro = flat(self.text.split("\n## ", 1)[0])
        for phrase in ("https://react.dev", "CC BY 4.0", "https://testing-library.com/docs", "MIT", "our own words"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, intro)

    def test_a_practice_needs_a_failure_scenario_on_the_review_scale(self):
        rules = flat(sections(self.text)[RULES])
        for phrase in ("failure scenario", "blocker", "major", "minor", "The change, not the codebase"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, rules)

    def test_every_check_cites_a_source_and_names_a_failure(self):
        found = checks(self.text)
        self.assertEqual(len(found), sum(len(v) for v in CHECKS.values()))
        for line in found:
            with self.subTest(check=line[:60]):
                self.assertRegex(line, SOURCE)
                self.assertIn("Failure:", line)

    def test_each_section_has_its_checks_each_once(self):
        for title, phrases in CHECKS.items():
            lines = items(sections(self.text).get(title, ""))
            for phrase in phrases:
                with self.subTest(section=title, check=phrase):
                    self.assertEqual(sum(phrase in line for line in lines), 1)

    def test_style_choices_are_not_findings_unless_a_defect_passes(self):
        body = flat(sections(self.text)[NOT_FINDINGS])
        for phrase in ("query", "`fireEvent`", "`container`", "unless", "defect"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, body)

    def test_it_repeats_no_check_heading_of_react_md(self):
        heading = re.compile(r"\*\*(.+?)\*\*")
        mine = {m.group(1) for line in checks(self.text) for m in [heading.search(line)] if m}
        theirs = {m.group(1) for line in checks(read(REACT)) for m in [heading.search(line)] if m}
        self.assertEqual(mine & theirs, set())


class AccuracyTests(unittest.TestCase):
    """Checks whose first wording would have filed false findings."""

    def item(self, heading):
        found = [flat(line) for line in checks(read(REFERENCE)) if heading in line]
        self.assertEqual(len(found), 1, heading)
        return found[0]

    def test_test_utils_flags_only_removed_apis_on_react_19(self):
        check = self.item("Removed `react-dom/test-utils` APIs.")
        for phrase in ("React 19", "`act` is still exported", "On React 18 nothing is removed", "not a finding"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, check)
        self.assertNotIn("The diff adds an import from `react-dom/test-utils`", check)

    def test_a_hook_in_a_memo_changes_the_hook_count_rather_than_throwing_at_once(self):
        check = self.item("A hook inside a callback or `try`.")
        self.assertRegex(check, r"event handler or an effect[^.;]*invalid hook call")
        self.assertRegex(check, r"`useMemo` callback[^.;]*Rendered fewer hooks than expected")
        self.assertRegex(check, r"in a reducer[^.;]*Rendered more hooks than during the previous render")

    def test_a_render_time_id_fails_on_hydration_not_on_its_own_label(self):
        check = self.item("A new value on every render.")
        self.assertNotIn("htmlFor", check)
        self.assertRegex(check, r"shown value[^.;]*hydration error")
        self.assertRegex(check, r"mismatched attribute[^.;]*only logs a warning")

    def test_the_state_reset_check_names_only_a_reachable_failure(self):
        check = self.item("State reset in an effect when the entity changes.")
        self.assertNotIn("submit in that window", check)
        self.assertIn("a field the effect forgets", check)
        self.assertIn("*Props copied into state*", check)


class ReactNineteenTests(unittest.TestCase):
    def setUp(self):
        self.body = sections(read(REFERENCE))[ACTIONS]

    def test_the_section_applies_to_react_19_only(self):
        intro = flat(self.body.split("\n- ", 1)[0])
        self.assertIn("React 19", intro)
        self.assertIn("Skip", intro)

    def test_each_check_cites_one_of_the_three_pages(self):
        for line in items(self.body):
            with self.subTest(check=line[:60]):
                self.assertRegex(line, r"\(https://react\.dev/reference/react/(useActionState|useOptimistic|use)#")

    def test_use_in_a_condition_or_loop_is_not_a_finding(self):
        self.assertRegex(flat(sections(read(REFERENCE))[NOT_FINDINGS]), r"`use` called in a condition or a loop")


class ReactChecklistTests(unittest.TestCase):
    def test_checks_react_dev_backs_link_to_their_page(self):
        lines = checks(read(REACT))
        for phrase, url in BACKED.items():
            with self.subTest(check=phrase):
                found = [line for line in lines if phrase in line]
                self.assertEqual(len(found), 1)
                self.assertIn("(%s)" % url, found[0])

    def test_it_points_at_the_new_reference(self):
        self.assertIn("(react-best-practices.md)", read(REACT))


class WiringTests(unittest.TestCase):
    def test_the_review_skill_sends_the_react_and_tests_passes_to_it(self):
        text = read(SKILL)
        row = next(line for line in text.splitlines() if line.startswith("| React |"))
        self.assertIn("(references/react-best-practices.md)", row)
        self.assertRegex(text, TESTS_ROUTING)

    def test_the_reviewer_agent_reads_it(self):
        text = read(AGENT)
        self.assertIn("skills/typescript-review/references/react-best-practices.md", text)
        self.assertRegex(text, TESTS_ROUTING)

    def test_the_readme_lists_it_with_both_sources(self):
        readme = flat(read(README))
        for phrase in ("`react-best-practices.md`", "https://react.dev", "https://testing-library.com/docs"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, readme)


if __name__ == "__main__":
    unittest.main(verbosity=2)
