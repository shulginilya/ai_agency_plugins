#!/usr/bin/env python3
"""Nothing memory says leads a user to replace their Claude settings file (#242).

A session once stopped at setup's hidden prompt, improvised a route through ~/.claude/settings.json and
told the user to replace its contents: hooks, permissions and plugins were lost. These tests hold every
memory document, and setup's stop message, to one safe route.
"""

from __future__ import annotations

import re
import unittest

from helpers import PLUGIN, SCRIPTS

ENV_URI = "AI_AGENCY_MEMORY_URI"
SETTINGS = re.compile(r"settings(\.local)?\.json")
# wording that tells someone to throw the file's other contents away
UNSAFE = re.compile(r"\b(replac\w*|overwrit\w*|empty|clear|wipe\w*)\b", re.I)


def documents():
    return sorted(p for p in PLUGIN.rglob("*.md") if "tests" not in p.parts)


def paragraphs(text):
    return [part for part in re.split(r"\n\s*\n", text) if part.strip()]


def unsafe_paragraphs(text):
    """Paragraphs that name a settings file and use replace/overwrite/empty wording outside a 'never'."""
    found = []
    for part in paragraphs(text):
        if not SETTINGS.search(part):
            continue
        for match in UNSAFE.finditer(part):
            before = part[max(0, match.start() - 60):match.start()].lower()
            # a "never" rule, or a warning that a file only looks empty, is not advice to empty it
            if not re.search(r"\b(never|not|n't|no)\b|\b(looks|seems|appears)\s*$", before):
                found.append(part.strip())
                break
    return found


def missing_merge_wording(text):
    """Paragraphs that pair the variable with a settings file but do not say merge one key after a backup."""
    found = []
    for part in paragraphs(text):
        if ENV_URI in part and SETTINGS.search(part):
            lower = part.lower()
            if not ("existing" in lower and "env" in lower and "back" in lower and "up" in lower):
                found.append(part.strip())
    return found


class CheckerTests(unittest.TestCase):
    """The checks themselves catch the wording that caused #242, and pass the safe wording."""

    def test_replace_advice_is_caught(self):
        bad = "If it is empty, replace the contents of ~/.claude/settings.json with this object."
        self.assertTrue(unsafe_paragraphs(bad))

    def test_a_never_rule_is_not_caught(self):
        good = "Never suggest replacing or overwriting ~/.claude/settings.json."
        self.assertFalse(unsafe_paragraphs(good))

    def test_a_warning_that_a_file_only_looks_empty_is_not_caught(self):
        good = "Keep ~/.claude/settings.json as it is: a file that looks empty rarely is."
        self.assertFalse(unsafe_paragraphs(good))

    def test_calling_an_empty_file_normal_is_caught(self):
        bad = "~/.claude/settings.json is empty, that is normal."
        self.assertTrue(unsafe_paragraphs(bad))

    def test_the_variable_without_merge_wording_is_caught(self):
        bad = "Put %s in the env block of ~/.claude/settings.json." % ENV_URI
        self.assertTrue(missing_merge_wording(bad))

    def test_the_variable_with_merge_wording_passes(self):
        good = ("Back up ~/.claude/settings.json, then add %s as one key in its existing env block."
                % ENV_URI)
        self.assertFalse(missing_merge_wording(good))


class DocumentTests(unittest.TestCase):
    def test_no_document_says_to_replace_a_settings_file(self):
        for path in documents():
            with self.subTest(path=str(path.relative_to(PLUGIN))):
                self.assertEqual(unsafe_paragraphs(path.read_text(encoding="utf-8")), [])

    def test_the_variable_in_a_settings_file_is_always_a_merge_after_a_backup(self):
        for path in documents():
            with self.subTest(path=str(path.relative_to(PLUGIN))):
                self.assertEqual(missing_merge_wording(path.read_text(encoding="utf-8")), [])

    def test_the_readme_says_how_to_set_the_variable_safely(self):
        text = (PLUGIN / "README.md").read_text(encoding="utf-8")
        self.assertTrue([p for p in paragraphs(text) if ENV_URI in p and SETTINGS.search(p)],
                        "the README names the variable but not where it goes safely")

    def test_setup_forbids_editing_or_replacing_a_settings_file(self):
        text = (PLUGIN / "commands" / "setup.md").read_text(encoding="utf-8").lower()
        self.assertIn("! python", text)
        self.assertRegex(text, r"never\s+(suggest|tell)[^.]*(creat|replac|overwrit)[^.]*settings")
        self.assertRegex(text, r"never\s+edit[^.]*settings")

    def test_the_stop_message_never_mentions_a_settings_file(self):
        source = (SCRIPTS / "setup_db.py").read_text(encoding="utf-8")
        self.assertIsNone(SETTINGS.search(source))


if __name__ == "__main__":
    unittest.main()
