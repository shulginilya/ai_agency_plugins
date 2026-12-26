#!/usr/bin/env python3
"""Smoke tests: React Compiler, the added accessibility checks, Node type stripping and the LTS rule."""

from __future__ import annotations

import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REFS = PLUGIN.parent / "_shared" / "skills" / "typescript-review" / "references"
REACT = REFS / "react.md"
A11Y = REFS / "accessibility.md"
NODE = REFS / "node.md"
GUIDE = REFS / "node-best-practices.md"
README = PLUGIN / "README.md"
WCAG = "https://www.w3.org/WAI/WCAG22/Understanding/"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def check(path: Path, title: str) -> str:
    found = [ln for ln in read(path).splitlines() if ln.startswith("- **%s" % title)]
    assert len(found) == 1, "%r appears %d times in %s" % (title, len(found), path.name)
    return found[0]


class Cases(unittest.TestCase):
    def assert_check(self, path: Path, title: str, *phrases: str):
        line = check(path, title)
        for phrase in ("Failure:",) + phrases:
            with self.subTest(check=title, phrase=phrase):
                self.assertIn(phrase, line)


class CompilerTests(unittest.TestCase):
    def section(self) -> str:
        text = read(REACT)
        start = text.index("\n## React Compiler\n") + 1
        return flat(text[start : text.index("\n## ", start + 3)])

    def test_how_to_tell_it_is_enabled(self):
        for phrase in ("babel-plugin-react-compiler", "`reactCompiler`", "react.dev/learn/react-compiler"):
            self.assertIn(phrase, self.section())

    def test_what_is_dropped_and_what_still_applies(self):
        for phrase in ("never ask for `useMemo`, `useCallback` or `memo`", '"use no memo"', "annotation",
                       "not a component or hook", "Never ask to remove"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, self.section())


class ExemptionTests(Cases):
    """What correct code looks like: each phrase keeps a check from flagging it."""

    def test_the_render_loop_check_defers_to_the_compiler(self):
        self.assertIn("React Compiler", check(REACT, "Effects that run every render"))

    def test_expo_enables_the_compiler_too(self):
        self.assertIn("experiments.reactCompiler", read(REACT))

    def test_node(self):
        line = check(NODE, "TypeScript that Node runs directly")
        for phrase in ("symlinked workspace package", "on Node 25 or earlier", "on 26 or later"):
            self.assertIn(phrase, line)

    def test_accessibility(self):
        structure = check(A11Y, "Structure shown only by layout")
        for phrase in ('`role="radiogroup"`', "column-header roles"):
            self.assertIn(phrase, structure)
        self.assertNotIn("one-time-code`)", check(A11Y, "A field about the user with no `autocomplete`"))
        self.assertNotIn('autoComplete="off"', check(A11Y, "Paste blocked where a secret is typed"))


class AccessibilityTests(Cases):
    def test_each_new_check_has_a_failure_and_a_w3c_source(self):
        for title, page in {
            "Paste blocked where a secret is typed": "accessible-authentication-minimum",
            "An action only a drag can do": "dragging-movements",
            "Zoom switched off": "resize-text",
            "A field about the user with no `autocomplete`": "identify-input-purpose",
            "Structure shown only by layout": "info-and-relationships",
            "Video with speech and no captions": "captions-prerecorded",
            "Content that moves on its own": "pause-stop-hide",
            "Focus lost on a client-side navigation": "focus-order",
        }.items():
            self.assert_check(A11Y, title, WCAG + page + ".html")

    def test_next_js_announces_its_own_navigations(self):
        self.assert_check(A11Y, "Focus lost on a client-side navigation", "Next.js")


class NodeTests(Cases):
    def test_type_stripping(self):
        self.assert_check(NODE, "TypeScript that Node runs directly", "`enum`", "parameter properties",
                          "`paths`", "`import type`", "`.tsx`", "nodejs.org/api/typescript.html", "not a finding")

    def test_the_lts_rule_no_longer_goes_by_odd_numbers_alone(self):
        self.assert_check(GUIDE, "A runtime that is not LTS", "From Node 27 every release becomes LTS",
                          "April 2026", "22 ends in April 2027", "24 in April 2028", "in April 2029",
                          "test matrix", "evolving-the-nodejs-release-schedule")
        self.assertNotIn("moved to an odd-numbered or end-of-life", read(GUIDE))


class ReadmeTests(unittest.TestCase):
    def test_the_readme_names_the_new_coverage(self):
        text = flat(read(README))
        for word in ("React Compiler", "blocked paste", "type stripping"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
