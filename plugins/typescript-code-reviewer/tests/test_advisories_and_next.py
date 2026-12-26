#!/usr/bin/env python3
"""Smoke tests: the advisory check, the Middleware rules and the Pages Router checks."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REVIEW = PLUGIN.parent / "_shared" / "skills" / "typescript-review"
REACT = REVIEW / "references" / "react.md"
SKILL = REVIEW / "SKILL.md"
COMMAND = PLUGIN / "commands" / "review.md"
README = PLUGIN / "README.md"
AUDIT = "npm audit --json --package-lock-only"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def flat(text: str) -> str:
    return " ".join(text.split())


def section(path: Path, heading: str) -> str:
    text = read(path)
    start = text.index("\n## %s\n" % heading) + 1
    end = text.find("\n## ", start + 3)
    return text[start : end if end > 0 else len(text)]


class Cases(unittest.TestCase):
    def assert_sourced(self, text: str, checks: dict):
        for title, page in checks.items():
            with self.subTest(check=title):
                found = [ln for ln in text.splitlines() if ln.startswith("- **%s" % title)]
                self.assertEqual(len(found), 1)
                self.assertIn("Failure:", found[0])
                self.assertIn(page, found[0])


class AdvisoryTests(unittest.TestCase):
    def advisories(self) -> str:
        return flat(section(SKILL, "2b. Check advisories"))

    def test_when_it_runs_and_what_it_reports(self):
        text = self.advisories()
        for phrase in (AUDIT, "`react` pass runs", "lockfile", "even when the diff does not change",
                       "never `fix`", "advisories were not checked", "`advisories`"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)

    def test_an_old_vulnerability_does_not_block_an_unrelated_change(self):
        text = self.advisories()
        self.assertIn("already there is a **minor**", text)
        self.assertIn("a version the change moves to", text)

    def test_an_untrusted_pr_is_never_audited(self):
        text = self.advisories()
        self.assertIn("Never run an audit for a PR that is not trusted", text)
        for name in (".pnpmfile.cjs", "yarnPath", ".npmrc"):
            self.assertIn(name, text)

    def test_workspaces_downgrades_and_ignore_settings_are_covered(self):
        text = self.advisories()
        for phrase in ("at or above it that holds the lockfile", "yarn npm audit --all --recursive --json",
                       "adds, upgrades or downgrades", "`findings`", "ignoreCves"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, text)
        guide = flat(read(REVIEW / "references" / "node-best-practices.md"))
        self.assertIn("added, upgraded or downgraded", guide)

    def test_a_check_with_findings_that_do_not_block_has_its_own_result(self):
        sys.path.insert(0, str(REVIEW / "scripts"))
        import review_report

        data = {"passes": ["types", "correctness", "tests"], "findings": [],
                "checks": [{"name": "advisories", "result": "findings"}]}
        out = review_report.render(review_report.judge(review_report.load(data)))
        self.assertIn("advisories findings", out)

    def test_the_command_runs_the_step_and_does_not_pre_approve_it(self):
        self.assertIn("section 2b", flat(read(COMMAND)))
        allowed = re.search(r"^allowed_tools: (.+)$", read(COMMAND), re.M).group(1)
        for word in ("audit", "npm", "pnpm", "yarn", "bun"):
            self.assertNotIn(word, allowed)

    def test_the_readme_says_what_the_audit_sends(self):
        text = flat(read(README))
        self.assertIn("dependency names and versions to the registry", text)


class MiddlewareTests(Cases):
    DOCS = "https://nextjs.org/docs/15/app/api-reference/file-conventions/middleware"

    def test_the_rules_react_md_refers_to_exist(self):
        text = read(REACT)
        self.assertIn("\n## Next.js: Middleware\n", text)
        self.assertNotIn("follows the Middleware rules", flat(text).replace("the Middleware rules above", ""))

    def test_each_check_says_what_fails(self):
        text = section(REACT, "Next.js: Middleware")
        self.assertIn("Next.js 15 or earlier", flat(text))
        self.assert_sourced(text, {
            "The middleware as the only access check": self.DOCS,
            "A matcher that misses": self.DOCS,
            "A middleware version with the authorization bypass": "GHSA-f82v-jwr5-mffw",
        })
        self.assertIn("as section 2b says", flat(text))
        for version in ("12.3.5", "13.5.9", "14.2.25", "15.2.3"):
            self.assertIn(version, text)


class PagesRouterTests(Cases):
    DOCS = "https://nextjs.org/docs/pages/"

    def test_each_check_says_what_fails(self):
        text = section(REACT, "Next.js: Pages Router")
        self.assertIn("`pages/`", text)
        self.assert_sourced(text, {
            "An API route or `getServerSideProps` with no access check": self.DOCS + "guides/authentication",
            "Private data returned as props": self.DOCS + "api-reference/functions/get-server-side-props",
            "A fallback page that reads missing props": self.DOCS + "api-reference/functions/get-static-paths",
            "A failed fetch cached as the page": "incremental-static-regeneration",
            "A webhook body already parsed": self.DOCS + "building-your-application/routing/api-routes",
            "A request that never gets a response": self.DOCS + "building-your-application/routing/api-routes",
        })


class WebhookTests(unittest.TestCase):
    def test_only_signatures_over_the_raw_body_need_the_parser_off(self):
        self.assertIn("computed over the raw body", flat(section(REACT, "Next.js: Pages Router")))


class ReadmeTests(unittest.TestCase):
    def test_the_readme_names_the_new_coverage(self):
        text = flat(read(README))
        for word in ("Middleware", "Pages Router", "advisories"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
