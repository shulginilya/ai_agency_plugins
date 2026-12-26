#!/usr/bin/env python3
"""Smoke tests: the Next.js 15+ async request APIs, and three findings fixed from earlier reviews."""

from __future__ import annotations

import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REVIEW = PLUGIN.parent / "_shared" / "skills" / "typescript-review"
REACT = REVIEW / "references" / "react.md"
NODE = REVIEW / "references" / "node.md"
SKILL = REVIEW / "SKILL.md"
README = PLUGIN / "README.md"
V15 = "https://nextjs.org/docs/app/guides/upgrading/version-15"
V16 = "https://nextjs.org/docs/app/guides/upgrading/version-16"


def flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def check(title: str) -> str:
    found = [ln for ln in REACT.read_text(encoding="utf-8").splitlines() if ln.startswith("- **%s" % title)]
    assert len(found) == 1, "%r appears %d times" % (title, len(found))
    return found[0]


class AsyncApiTests(unittest.TestCase):
    CHECKS = [
        ("`params` or `searchParams` read without `await`",
         ("`slug` is `undefined`", "`use(props.params)`", "`Promise<...>`", "Pages Router", "`generateStaticParams`", "`useParams()`", "on 16 only")),
        ("`cookies()`, `headers()` or `draftMode()` used without `await`",
         ("is not a function", "development warning", "`await cookies()`")),
        ("An `UnsafeUnwrapped` cast or a codemod error comment left in",
         ("UnsafeUnwrappedCookies", "Rate it as the checks above", "resolve them")),
    ]

    def test_each_check_names_a_failure_both_guides_and_what_is_exempt(self):
        for title, phrases in self.CHECKS:
            line = check(title)
            for phrase in ("Failure:", V15, V16) + phrases:
                with self.subTest(check=title, phrase=phrase):
                    self.assertIn(phrase, line)

    def test_the_id_check_is_for_16(self):
        line = check("An `id` read without `await` on 16")
        for phrase in ("Failure:", V16, "`sitemap`", "`NaN`", "`generateImageMetadata`", "`await id`", "not a finding there"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, line)

    def test_one_severity_rule_covers_the_section(self):
        text = flat(REACT)
        for phrase in ("is a **minor** because it works with a development warning", "rate the failure by the review's scale"):
            self.assertIn(phrase, text)

    def test_the_section_says_the_version(self):
        text = REACT.read_text(encoding="utf-8")
        self.assertEqual(text.count("\n## Next.js 15 and later: async request APIs\n"), 1)
        for phrase in ("Apply this section on Next.js 15 or later", "synchronous access is removed"):
            self.assertIn(phrase, flat(REACT))


class FixedFindingsTests(unittest.TestCase):
    def test_an_ignore_setting_already_there_is_reported(self):
        text = flat(SKILL)
        self.assertIn("whether the diff adds it or it was already there", text)
        self.assertIn("List the ignored advisories next to the `advisories` check", text)
        for phrase in ("one that was already ignored, at a version the change does not move, is a **minor**", "A setting the diff adds or changes is a finding too",
                       "`audit.ignore`", "`pnpm-workspace.yaml`", "`ignoreGhsas`"):
            self.assertIn(phrase, text)

    def test_use_action_state_is_in_the_next_14_scope(self):
        self.assertIn("`useFormStatus`, `useActionState`, `useOptimistic` and `use()` also apply", flat(REACT))
        self.assertIn("`useFormState` stands for `useActionState`", flat(REACT))

    def test_an_allowance_in_ci_counts(self):
        text = flat(NODE)
        for phrase in ("a CI or Dockerfile install command", "`npm_config_allow_git`", "`npm_config_allow_remote`"):
            self.assertIn(phrase, text)

    def test_readme_names_the_coverage(self):
        text = flat(README)
        for word in ("async request APIs", "`params`", "`cookies()`"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
