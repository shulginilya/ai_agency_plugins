#!/usr/bin/env python3
"""Smoke tests: the added accessibility checks, and three wording fixes from the review of PR 222."""

from __future__ import annotations

import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REVIEW = PLUGIN.parent / "_shared" / "skills" / "typescript-review"
A11Y = REVIEW / "references" / "accessibility.md"
REACT = REVIEW / "references" / "react.md"
SKILL = REVIEW / "SKILL.md"
README = PLUGIN / "README.md"
W = "https://www.w3.org/WAI/WCAG22/Understanding/"


def flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def check(title: str) -> str:
    found = [ln for ln in A11Y.read_text(encoding="utf-8").splitlines() if ln.startswith("- **%s" % title)]
    assert len(found) == 1, "%r appears %d times" % (title, len(found))
    return found[0]


class NewChecksTests(unittest.TestCase):
    CHECKS = [
        ("A positive `tabIndex`.",
         ("`tabIndex={1}`", "Failure:", "developer.mozilla.org", W + "focus-order.html", "`tabIndex={0}`")),
        ("A show-and-hide button with no state.",
         ("`aria-expanded`", "Failure:", "apg/patterns/disclosure", "`<details>`", "menu")),
        ("A time limit the user cannot extend.",
         ("`setTimeout`", "Failure:", W + "timing-adjustable.html", "20 seconds", "20 hours")),
        ("A hard-coded `id` in a component rendered more than once.",
         ("`useId`", "Failure:", "react.dev/reference/react/useId", "htmlFor=", "rendered once")),
        ("An `iframe` with no `title`.",
         ("Failure:", "Techniques/html/H64", "`aria-hidden`", "tracking")),
        ("A name on an element that cannot have one.",
         ("`aria-label`", "Failure:", "wai-aria-1.2", "`aria-labelledby`", "another file")),
        ("A new Next.js page with no title.",
         ("`metadata`", "Failure:", W + "page-titled.html", "`title.template`", "layout")),
    ]

    def test_each_check_names_a_failure_a_source_and_what_is_exempt(self):
        for title, phrases in self.CHECKS:
            line = check(title)
            for phrase in phrases:
                with self.subTest(check=title, phrase=phrase):
                    self.assertIn(phrase, line)

    def test_the_anchor_without_href_is_in_the_mouse_only_check(self):
        line = check("A control only a mouse can use.")
        self.assertIn("`a` with no `href`", line)
        self.assertNotIn("`a` with no `href` (or", line)
        self.assertIn("reachable and works with Enter", line)

    def test_round_1_wording_of_the_new_checks(self):
        self.assertIn("or an error disappears before it can be read", check("A time limit the user cannot extend."))
        self.assertIn("turns the limit off or lengthens it at least tenfold", check("A time limit the user cannot extend."))
        self.assertIn("opens a modal dialog", check("A show-and-hide button with no state."))
        title = check("A new Next.js page with no title.")
        for phrase in ("site-wide", "renders itself", "only where no layout above sets a `title`", "more than one `<title>`"):
            self.assertIn(phrase, title)


class WordingFixesTests(unittest.TestCase):
    def test_a_plain_object_params_type_can_fail_the_build_on_15(self):
        text = flat(REACT)
        for phrase in ("a plain-object type for `params` or `searchParams` in a TypeScript project",
                       "can fail `next build`"):
            self.assertIn(phrase, text)

    def test_the_params_check_says_a_plain_object_type_fails_the_build(self):
        line = [ln for ln in REACT.read_text(encoding="utf-8").splitlines()
                if ln.startswith("- **`params` or `searchParams` read without `await`")][0]
        self.assertIn("fails `next build` on 15", line)

    def test_an_ignored_advisory_is_rated_as_the_advisory_itself(self):
        text = flat(SKILL)
        for phrase in ("rate an ignored advisory as the next paragraph rates the advisory",
                       "one that was already ignored, at a version the change does not move, is a **minor**",
                       "pnpm 12.4 and later lists ignored advisories separately",
                       "report each once"):
            self.assertIn(phrase, text)
        self.assertNotIn("since the audit cannot show it", text)

    def test_readme_names_the_new_coverage(self):
        text = flat(README)
        for word in ("`aria-expanded`", "time limits", "page titles"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
