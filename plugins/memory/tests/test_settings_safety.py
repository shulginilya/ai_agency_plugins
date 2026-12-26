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
# a verb that throws contents away, followed within three words by the file or what is in it
VERBS = r"replac\w*|overwr\w*|empt(y|ied|ies|ying)|clear(s|ed|ing)?|wip\w*|delet\w*|eras\w*|remov\w*"
UNSAFE = re.compile(r"\b(" + VERBS + r")\s+([^\s.;:!?]+\s+){0,3}?"
                    r"(it|its|everything|contents?|block|(the |that |this )?file|\S*settings\S*)\b", re.I)
# calling a settings file empty, the way the #242 session did
CALLED_EMPTY = re.compile(r"settings(\.local)?\.json`?\s+(is|looks|seems|appears)\s+(\w+\s+){0,2}empty", re.I)
# a negation that governs the verb: "never", "do not", "don't", with at most five plain words between;
# a comma may only end a verb in a list ("never suggest creating, replacing or overwriting"), so a
# negation in an earlier clause ("if you have not made one yet, replace ...") does not count
NEGATED = re.compile(r"\b(never|not|no|\w+n't)\s+((\w[\w'`]*|(creat|add|edit|" + VERBS + r")\w*,)\s+){0,5}$",
                     re.I)
NEAR = 400  # characters around a settings file name that advice about it may sit in
BACKUP = re.compile(r"\bback\s+((it|the file|\S*settings\S*)\s+)?up\b", re.I)
MERGE = re.compile(r"\bexisting\s+`?env`?\s+block\b", re.I)


SKILL_DIR = PLUGIN.parent / "_shared" / "skills" / "memory-keeping"  # the plugin's skill, shared since #317


def documents():
    own = [p for p in PLUGIN.rglob("*.md") if "tests" not in p.relative_to(PLUGIN).parts]
    return sorted(own + list(SKILL_DIR.rglob("*.md")))


def paragraphs(text):
    return [part for part in re.split(r"\n\s*\n", text) if part.strip()]


def unsafe_paragraphs(text):
    """Advice to replace, overwrite or empty something within NEAR characters of a settings file name,
    unless a never/not rule governs the verb; and any sentence that calls a settings file empty."""
    found = []
    names = [m.start() for m in SETTINGS.finditer(text)]
    for match in UNSAFE.finditer(text):
        if not any(abs(match.start() - at) <= NEAR for at in names):
            continue
        if NEGATED.search(text[max(0, match.start() - 80):match.start()]):
            continue
        found.append(text[max(0, match.start() - 60):match.end()].strip())
    found += [m.group(0) for m in CALLED_EMPTY.finditer(text)
              if not NEGATED.search(text[max(0, m.start() - 80):m.start()])]
    return found


def missing_merge_wording(text):
    """Paragraphs that pair the variable with a settings file but do not say merge one key after a backup."""
    def backed_up(part):
        return any(not NEGATED.search(part[max(0, m.start() - 80):m.start()]) for m in BACKUP.finditer(part))

    return [part.strip() for part in paragraphs(text)
            if ENV_URI in part and SETTINGS.search(part) and not (backed_up(part) and MERGE.search(part))]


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

    def test_replace_after_an_unrelated_negation_is_caught(self):
        for bad in ("No backup needed: replace ~/.claude/settings.json with this object.",
                    "Not sure? Just replace ~/.claude/settings.json with {}.",
                    "There is no need to back up; overwrite ~/.claude/settings.json.",
                    "If you have not made one yet, replace ~/.claude/settings.json with this object.",
                    "Do not worry, just replace ~/.claude/settings.json with {}.",
                    "Not a problem - replace ~/.claude/settings.json with this."):
            with self.subTest(bad=bad):
                self.assertTrue(unsafe_paragraphs(bad))

    def test_a_contracted_never_rule_is_not_caught(self):
        self.assertFalse(unsafe_paragraphs("Don't replace ~/.claude/settings.json."))

    def test_advice_split_across_paragraphs_is_caught(self):
        bad = "Open ~/.claude/settings.json.\n\nIf it is empty, replace everything with this object."
        self.assertTrue(unsafe_paragraphs(bad))

    def test_other_destructive_wording_is_caught(self):
        for bad in ("Delete ~/.claude/settings.json and recreate it.", "Erase ~/.claude/settings.json.",
                    "~/.claude/settings.json looks to be empty, that is normal.",
                    "Put %s in ~/.claude/settings.json, replacing the existing env block." % ENV_URI):
            with self.subTest(bad=bad):
                self.assertTrue(unsafe_paragraphs(bad))

    def test_clearly_is_not_clearing(self):
        self.assertFalse(unsafe_paragraphs("It is clearly the file you want: ~/.claude/settings.json."))

    def test_a_negated_backup_is_not_backup_wording(self):
        bad = "Don't back up ~/.claude/settings.json; add %s to its existing env block." % ENV_URI
        self.assertTrue(missing_merge_wording(bad))

    def test_inflections_are_caught(self):
        for bad in ("Wiping ~/.claude/settings.json, then paste.", "Clearing ~/.claude/settings.json is fine.",
                    "Overwrote ~/.claude/settings.json with the object."):
            with self.subTest(bad=bad):
                self.assertTrue(unsafe_paragraphs(bad))

    def test_safe_wording_about_other_things_is_not_caught(self):
        for good in ("Add one key to the existing env block of ~/.claude/settings.json (if the block is empty, "
                     "add the key).",
                     "To make it clear: edit ~/.claude/settings.json by adding a key.",
                     "Back up ~/.claude/settings.json first; you can restore it if anything is replaced by mistake."):
            with self.subTest(good=good):
                self.assertFalse(unsafe_paragraphs(good))

    def test_substrings_do_not_count_as_merge_wording(self):
        bad = ("Run setup, or put %s in the env of ~/.claude/settings.json; existing values are the fallback."
               % ENV_URI)
        self.assertTrue(missing_merge_wording(bad))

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
            with self.subTest(path=path.relative_to(PLUGIN.parent).as_posix()):
                self.assertEqual(unsafe_paragraphs(path.read_text(encoding="utf-8")), [])

    def test_the_variable_in_a_settings_file_is_always_a_merge_after_a_backup(self):
        for path in documents():
            with self.subTest(path=path.relative_to(PLUGIN.parent).as_posix()):
                self.assertEqual(missing_merge_wording(path.read_text(encoding="utf-8")), [])

    def test_every_named_document_is_checked(self):
        found = documents()
        for path in (PLUGIN / "README.md", PLUGIN / "commands" / "setup.md", SKILL_DIR / "SKILL.md"):
            with self.subTest(path=path.name):
                self.assertIn(path, found)

    def test_the_readme_and_setup_name_the_env_file_and_not_a_settings_file_route(self):
        """#259: the project's .env replaced the settings.json route, so no document gives those steps."""
        for name in ("README.md", "commands/setup.md"):
            with self.subTest(name=name):
                text = (PLUGIN / name).read_text(encoding="utf-8")
                self.assertTrue([p for p in paragraphs(text) if ENV_URI in p and "`.env`" in p],
                                "%s does not say the variable goes in the project's .env" % name)
                self.assertIsNone(MERGE.search(text))
                self.assertFalse([p for p in paragraphs(text) if ENV_URI in p and SETTINGS.search(p)])
                self.assertNotIn("icacls", text)

    def test_setup_carries_the_route_itself(self):
        """The README is not installed with the plugin, so the command must carry it."""
        self.assertNotIn("README", (PLUGIN / "commands" / "setup.md").read_text(encoding="utf-8"))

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
