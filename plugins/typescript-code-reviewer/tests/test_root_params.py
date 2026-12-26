#!/usr/bin/env python3
"""Smoke tests: the Next.js 16.3 root params checks."""

from __future__ import annotations

import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REACT = PLUGIN.parent / "_shared" / "skills" / "typescript-review" / "references" / "react.md"
README = PLUGIN / "README.md"
DOC = "https://nextjs.org/docs/app/api-reference/functions/next-root-params"
POST = "https://nextjs.org/blog/next-16-3"
HEADING = "\n## Next.js 16.3 and later: root params\n"


def flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def check(title: str) -> str:
    found = [ln for ln in REACT.read_text(encoding="utf-8").splitlines() if ln.startswith("- **%s" % title)]
    assert len(found) == 1, "%r appears %d times" % (title, len(found))
    return found[0]


class RootParamsTests(unittest.TestCase):
    CHECKS = [
        ("A root param getter read without `await`.",
         ("`await lang()`", "Failure:", DOC, "`[object Promise]`", "`params` prop")),
        ("A root param getter called where it is unsupported.",
         ("Failure:", DOC, POST, "Route Handler", "Server Action", "Client Component",
          "a nested `generateStaticParams`", "`use cache`", "not a finding")),
        ("A root param with Cache Components and no `generateStaticParams`.",
         ("`cacheComponents`", "Failure:", DOC, "at least one value", "the build fails",
          "from any `generateStaticParams` on its path", "every root param needs a value")),
    ]

    def test_each_check_names_a_failure_a_source_and_what_is_exempt(self):
        for title, phrases in self.CHECKS:
            line = check(title)
            for phrase in phrases:
                with self.subTest(check=title, phrase=phrase):
                    self.assertIn(phrase, line)

    def test_the_section_says_the_version_and_is_placed_after_the_async_apis(self):
        text = REACT.read_text(encoding="utf-8")
        self.assertEqual(text.count(HEADING), 1)
        self.assertLess(text.index("## Next.js 15 and later: async request APIs"), text.index(HEADING))
        self.assertLess(text.index(HEADING), text.index("## Next.js: redirects and not-found"))
        for phrase in ("Apply this section on Next.js 16.3 or later", "`next/root-params`"):
            self.assertIn(phrase, flat(REACT))

    def test_round_2_wording_of_the_unsupported_places(self):
        line = check("A root param getter called where it is unsupported.")
        for phrase in ("`unstable_cache`", "throws at run time", "permanent", "except Route Handlers",
                       "whose root param comes from a parent `generateStaticParams`",
                       "not nested inside `unstable_cache`", "with no parent providing it fails the build"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, line)
        self.assertNotIn("cannot be relied on", line)
        for phrase in ("in Proxy", "resolves to `undefined`", "`request.nextUrl.pathname`", "`/undefined/`"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, line)
        self.assertNotIn("Server Action, Proxy or `unstable_cache` the call throws", line)

    def test_the_preamble_limits_the_planned_support_to_route_handlers(self):
        text = flat(REACT)
        self.assertIn("before reporting a Route Handler call", text)
        self.assertNotIn("before reporting the second check", text)

    def test_a_segment_below_the_root_layout_has_no_getter(self):
        line = check("A root param getter read without `await`.")
        self.assertIn("has no getter", line)
        self.assertIn("fails the build", line)
        self.assertNotIn("is not a finding here", line)

    def test_readme_names_the_coverage(self):
        text = flat(README)
        self.assertIn("root params", text)
        self.assertIn("called where unsupported", text)
        self.assertNotIn("used outside a Server Component", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
