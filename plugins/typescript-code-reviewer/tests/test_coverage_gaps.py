#!/usr/bin/env python3
"""Smoke tests: the accessibility reference and the Next.js and Node.js checks, and how they are routed."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REVIEW = PLUGIN.parent / "_shared" / "skills" / "typescript-review"
A11Y = REVIEW / "references" / "accessibility.md"
REACT = REVIEW / "references" / "react.md"
NODE = REVIEW / "references" / "node.md"
SKILL = REVIEW / "SKILL.md"
COMMAND = PLUGIN / "commands" / "review.md"
AGENT = PLUGIN / "agents" / "typescript-reviewer.md"
README = PLUGIN / "README.md"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def section(path: Path, heading: str) -> str:
    text = read(path)
    start = text.index("\n## %s\n" % heading) + 1
    end = text.find("\n## ", start + 3)
    return text[start : end if end > 0 else len(text)]


def check(text: str, title: str) -> str:
    found = [line for line in text.splitlines() if line.startswith("- **%s" % title)]
    assert len(found) == 1, "%r appears %d times" % (title, len(found))
    return found[0]


class Cases(unittest.TestCase):
    def assert_sourced(self, text: str, checks: dict):
        for title, page in checks.items():
            with self.subTest(check=title):
                line = check(text, title)
                self.assertIn("Failure:", line)
                self.assertIn(page, line)


class AccessibilityTests(Cases):
    WCAG = "https://www.w3.org/WAI/WCAG22/Understanding/"
    APG = "https://www.w3.org/WAI/ARIA/apg/patterns/"

    def test_each_check_has_a_failure_and_a_w3c_source(self):
        self.assert_sourced(read(A11Y), {
            "A control only a mouse can use": self.WCAG + "keyboard.html",
            "A keyboard trap": self.WCAG + "no-keyboard-trap.html",
            "The focus indicator removed": self.WCAG + "focus-visible.html",
            "A modal dialog that does not hold focus": self.APG + "dialog-modal/",
            "A menu without its keyboard": self.APG + "menubar/",
            "Tabs without their keyboard": self.APG + "tabs/",
            "A control with no name": self.WCAG + "name-role-value.html",
            "An image with no text alternative": self.WCAG + "non-text-content.html",
            "Focusable content hidden from screen readers": "https://www.w3.org/TR/wai-aria-1.2/#aria-hidden",
            "A status nobody hears": self.WCAG + "status-messages.html",
            "A form error that is only visual": self.WCAG + "error-identification.html",
        })

    def test_the_four_checks_react_md_had_are_still_there(self):
        for phrase in ("`onClick` on a `div`", "An icon-only button", "an input with no label",
                       "focus does not return on close"):
            with self.subTest(check=phrase):
                self.assertEqual(flat(read(A11Y)).count(phrase), 1)

    def test_what_needs_a_rendered_page_is_never_a_finding(self):
        never = flat(section(A11Y, "Not findings"))
        for word in ("contrast", "layout", "heading order", "target size"):
            self.assertIn(word, never)

    def test_the_react_pass_reads_it_from_every_route(self):
        self.assertIn("(accessibility.md)", section(REACT, "Accessibility"))
        for path in (SKILL, AGENT):
            with self.subTest(path=path.name):
                self.assertIn("references/accessibility.md", read(path))
        self.assertIn("accessibility.md", read(COMMAND))

    def test_stylesheets_are_not_reviewed(self):
        self.assertIn("Stylesheets are not reviewed", flat(section(A11Y, "Not findings")))
        self.assertIn("Stylesheets are not reviewed", flat(read(README)))
        for path in (A11Y, REACT, SKILL, COMMAND, AGENT):
            with self.subTest(path=path.name):
                self.assertNotRegex(read(path), r"\.(css|scss|sass|less)\b|[Cc]hanged\s+stylesheets")


class NextTests(Cases):
    DOCS = "https://nextjs.org/docs/app/"

    def test_control_flow_errors_swallowed_by_catch(self):
        text = section(REACT, "Next.js: redirects and not-found")
        self.assert_sourced(text, {
            "`redirect()` or `notFound()` caught": self.DOCS + "api-reference/functions/unstable_rethrow",
        })

    def test_the_previous_caching_model_says_when_it_applies(self):
        text = section(REACT, "Next.js: caching without Cache Components")
        self.assertIn("`cacheComponents: true`", text)
        self.assertIn("Next.js 14 and 15 cache by default differently", flat(text))
        self.assertIn("upgrades to 15 or later", flat(text))
        self.assert_sourced(text, {
            "A write that leaves the cached read": "guides/caching-without-cache-components",
            "An `unstable_cache` key that misses": self.DOCS + "api-reference/functions/unstable_cache",
            "A page frozen at build time": "guides/caching-without-cache-components",
            "A default that depends on the version": "guides/upgrading/version-15",
        })


class NodeTests(Cases):
    HEADING = "Requests from other sites and services"

    def test_webhooks_cors_and_csrf(self):
        self.assert_sourced(section(NODE, self.HEADING), {
            "A webhook trusted unverified": "validating-webhook-deliveries",
            "Any origin allowed with credentials": "developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CORS",
            "A cookie-authenticated write": "Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html",
        })

    def test_cors_and_csrf_say_what_already_protects(self):
        text = section(NODE, self.HEADING)
        cors = check(text, "Any origin allowed with credentials")
        csrf = check(text, "A cookie-authenticated write")
        self.assertIn("not a finding", cors)
        for word in ("Server Action", "`Authorization` header", "not a finding"):
            self.assertIn(word, csrf)


class ExemptionTests(unittest.TestCase):
    """What correct code looks like: each phrase keeps a check from flagging it."""

    def assert_says(self, path: Path, title: str, *phrases: str):
        line = check(read(path), title)
        for phrase in phrases:
            with self.subTest(check=title, phrase=phrase):
                self.assertIn(phrase, line)

    def test_accessibility(self):
        self.assert_says(A11Y, "A control only a mouse can use", "the keyboard already reaches another way")
        self.assert_says(A11Y, "The focus indicator removed", "`outline-hidden`", "`:focus:not(:focus-visible)`",
                         "`tabindex=\"-1\"`")
        self.assert_says(A11Y, "A control with no name", "`title`", "wrapping `<label>`", "a **minor**")
        self.assert_says(A11Y, "A form error that is only visual", "names the field", "live region")

    def test_next(self):
        self.assert_says(REACT, "`redirect()` or `notFound()` caught", "already navigated")
        self.assert_says(REACT, "A write that leaves the cached read", "`updateTag`", "`{ expire: 0 }`", "`'max'`")
        self.assert_says(REACT, "A page frozen at build time", "on the server", "in the browser")
        self.assert_says(REACT, "A default that depends on the version", "13 and 14", "`cookies()` or `headers()`",
                         "`POST` Route Handler", "`Authorization`")

    def test_cors_names_which_origins_get_the_cookie(self):
        self.assert_says(NODE, "Any origin allowed with credentials", "`SameSite=None`", "same-site")


class ReadmeTests(unittest.TestCase):
    def test_the_readme_names_the_new_coverage(self):
        text = flat(read(README))
        for word in ("`accessibility.md`", "WCAG 2.2", "webhook", "CSRF", "without Cache Components"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
