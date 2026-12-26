#!/usr/bin/env python3
"""Smoke tests: React 19 forms and APIs, secrets and server-only code, and Next.js built-ins."""

from __future__ import annotations

import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REACT = PLUGIN.parent / "_shared" / "skills" / "typescript-review" / "references" / "react.md"
README = PLUGIN / "README.md"
R = "https://react.dev/reference/"
N = "https://nextjs.org/docs/app/"

# (title, source link, phrases that keep correct code from being flagged or name the failure)
CHECKS = [
    ("A pending state that never turns on", R + "react-dom/hooks/useFormStatus", ("always `false`",)),
    ("Typed input lost after a returned error", R + "react-dom/components/form",
     ("resets uncontrolled fields", "`defaultValue`", "is not a finding", "React 19 only", "Next.js 14")),
    ("An action called outside an Action", R + "react/useActionState", ("`startTransition`", "`useOptimistic`")),
    ("An optimistic value the real state never confirms", R + "react/useOptimistic", ("Reverting on failure is correct", "`revalidatePath`", "`router.refresh()`")),
    ("An expected error thrown from a Server Function", N + "getting-started/error-handling",
     ("nearest error boundary", "return expected errors")),
    ("A promise made during render passed to `use()`", R + "react/use", ("Server Component", "not a finding")),
    ("`use()` inside `try`/`catch`", R + "react/use", ("error boundary",)),
    ("`ref` read as a prop on React 18", "https://react.dev/blog/2024/12/05/react-19", ("`forwardRef`", "React 19 or later")),
    ("A secret in a `NEXT_PUBLIC_` variable", N + "guides/environment-variables",
     ("publishable key", "inlined", "blocker")),
    ("A `NEXT_PUBLIC_` variable the build cannot inline", N + "guides/environment-variables",
     ("`process.env[", "frozen")),
    ("A server-only module that can still reach the browser", N + "guides/data-security",
     ("import 'server-only'", "minor", "needs no marker")),
    ("A remote image host Next.js is not set up for", N + "api-reference/components/image",
     ("`images.remotePatterns`", "`images.domains`", "`unoptimized`")),
    ("`<Image>` with no size", N + "api-reference/components/image", ("`fill`", "static import")),
    ("An error boundary file that is not a Client Component", N + "getting-started/error-handling",
     ("`'use client'`", "`global-error`")),
    ("An event-handler error expected to reach the error boundary", N + "getting-started/error-handling",
     ("`startTransition`", "`useState`", "`useEffect`")),
    ("Metadata that Next.js rejects", N + "api-reference/functions/generate-metadata",
     ("`'use client'`", "the same file", "layout")),
    ("Metadata fetched twice", N + "api-reference/functions/generate-metadata", ("`cache()`", "memoized")),
]


def lines() -> list:
    return REACT.read_text(encoding="utf-8").splitlines()


def check(title: str) -> str:
    found = [ln for ln in lines() if ln.startswith("- **%s" % title)]
    assert len(found) == 1, "%r appears %d times" % (title, len(found))
    return found[0]


class Tests(unittest.TestCase):
    def test_each_check_names_a_failure_a_source_and_what_is_exempt(self):
        for title, link, phrases in CHECKS:
            line = check(title)
            for phrase in ("Failure:", link) + phrases:
                with self.subTest(check=title, phrase=phrase):
                    self.assertIn(phrase, line)

    def test_sections_exist_once_and_in_order(self):
        text = REACT.read_text(encoding="utf-8")
        heads = ["## React 19: forms and newer APIs", "## Next.js: secrets, server-only code and built-ins",
                 "## Next.js: redirects and not-found"]
        for head in heads:
            self.assertEqual(text.count("\n" + head + "\n"), 1, head)
        self.assertEqual([text.index(h) for h in heads], sorted(text.index(h) for h in heads))

    def test_the_app_router_scope_is_stated_in_the_section(self):
        text = " ".join(REACT.read_text(encoding="utf-8").split())
        self.assertIn("checks are for the App Router. On the Pages Router, `import 'server-only'` fails the build", text)

    def test_versions_are_said(self):
        text = " ".join(REACT.read_text(encoding="utf-8").split())
        for phrase in ("only where the project is on React 19", "`package.json`", "Next.js App Router", "`useFormState` stands for `useActionState`"):
            self.assertIn(phrase, text)

    def test_forwardref_on_react_19_is_not_a_finding(self):
        text = " ".join(REACT.read_text(encoding="utf-8").split())
        self.assertIn("`forwardRef` where React 19 accepts `ref` as a prop", text)

    def test_readme_names_the_coverage(self):
        text = " ".join(README.read_text(encoding="utf-8").split())
        for word in ("`useActionState`", "`NEXT_PUBLIC_`", "`next/image`"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
