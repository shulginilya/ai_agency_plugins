#!/usr/bin/env python3
"""The per-repository crew roster: .claude/crew.json and roster.py (#229)."""

from __future__ import annotations

import contextlib
import io
import json
import re
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "crew-workflow" / "scripts"
ROSTER = SCRIPTS / "roster.py"
sys.path.insert(0, str(SCRIPTS))
import roster  # noqa: E402

ROLES = ["developer", "designer", "scrum-master", "qa", "devops", "code-reviewer"]
DEFAULT = {r: [r] for r in ROLES}


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        (self.repo / ".git").mkdir()
        self.config = self.repo / ".claude" / "crew.json"

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROSTER), *args, "--repo", str(self.repo)],
                              capture_output=True, text=True, check=False)

    def saved(self):
        return json.loads(self.config.read_text(encoding="utf-8"))


class RosterTest(RepoCase):
    def test_without_a_config_the_default_crew_applies(self):
        self.assertEqual(roster.effective(roster.load_members(), {}), DEFAULT)
        result = self.cli("show")
        self.assertEqual(result.returncode, 0, result.stderr)
        for role in ROLES:
            self.assertIn([role, role, "general"], [row.split()[:3] for row in self.table(result.stdout)[2]])
        self.assertIsNone(roster.roster_line(self.repo))
        self.assertFalse(self.config.exists())

    def table(self, out):
        """The table's header and rows (blank lines between members left out), up to the note."""
        lines = out.split("\n\nChanged from")[0].splitlines()
        start = next(i for i, line in enumerate(lines) if line.startswith("Role "))
        return lines[start], lines[start + 1], [line for line in lines[start + 2:] if line.strip()]

    def assertAligned(self, out):
        header, rule, rows = self.table(out)
        starts = [header.index(name) for name in ("Role", "Member", "Specialty", "Command")]
        self.assertEqual(set(rule), {"-", " "}, rule)
        for row in [rule] + rows:
            for start in starts[1:]:
                self.assertEqual(row[start - 2:start], "  ", "%r: a column runs into the next" % row)
            cells = [row[a:b].strip() for a, b in zip(starts, starts[1:] + [None])]
            for cell, (a, b) in zip(cells, zip(starts, starts[1:] + [None])):
                if cell:
                    self.assertNotEqual(row[a], " ", "%r: a cell does not start at its column" % row)
        return starts, rows

    def test_show_is_one_aligned_table_without_markdown(self):
        out = self.cli("show").stdout
        self.assertNotIn("|", out)
        self.assertRegex(self.table(out)[1], r"^-+(  -+)*$")
        self.assertLessEqual(max(len(line) for line in out.splitlines()), 100, out)
        starts, rows = self.assertAligned(out)
        self.assertEqual(rows[0].split(), ["developer", "developer", "general", "/developer:address-review"])
        self.assertEqual(rows[1].split(), ["/developer:bisect"], "role, member and specialty only on the first row")
        self.assertEqual(rows[1].index("/developer:bisect"), starts[3])

    def test_every_command_is_a_row_of_the_table(self):
        out = self.cli("show").stdout
        _, rows = self.assertAligned(out)
        commands = [row.split(None, 3)[-1] if not row.startswith(" ") else row.strip() for row in rows]
        members = roster.load_members()
        for role, plugins in roster.effective(members, {}).items():
            for plugin in plugins:
                for command in roster.steps_of(members, role, plugin).values():
                    self.assertIn(command, commands)
        self.assertNotIn("developer (developer):", out, "no separate list under the table")

    def test_show_stays_narrow_and_aligned_on_a_changed_crew(self):
        for setup in (("use", "typescript"), ("use", "default"), ("add", "typescript-code-reviewer"),
                      ("remove", "designer")):
            with self.subTest(setup):
                self.assertEqual(self.cli(*setup).returncode, 0)
                for args in (("show",), ("show", "--brief")):
                    out = self.cli(*args).stdout
                    self.assertLessEqual(max(len(line) for line in out.splitlines()), 100, out)
                    self.assertAligned(out)
                    self.assertNotIn("|", out)
        out = self.cli("show").stdout
        self.assertIn("- code-reviewer is typescript-code-reviewer (moves its cards)", out)
        self.assertIn("- designer is off", out)
        self.assertIn("Changed from the default crew (.claude/crew.json):", out)
        self.assertIn("review: /typescript-code-reviewer", roster.roster_line(self.repo), "the session line keeps them")

    def test_an_off_role_is_one_skipped_row(self):
        self.cli("remove", "designer")
        for args in (("show",), ("show", "--brief")):
            _, _, rows = self.table(self.cli(*args).stdout)
            self.assertIn(["designer", "off", "-", "skipped"], [row.split() for row in rows])

    def test_the_note_comes_under_the_table(self):
        self.cli("remove", "designer")
        out = self.cli("show").stdout
        self.assertLess(out.index("/code-reviewer:review"), out.index("Changed from the default crew"))

    def test_brief_is_one_row_per_member_with_its_count(self):
        out = self.cli("show", "--brief").stdout
        _, rows = self.assertAligned(out)
        members = roster.load_members()
        n = len(roster.steps_of(members, "developer", "developer"))
        self.assertIn(["developer", "developer", "general", "/developer:*", "(%d)" % n], [row.split() for row in rows])
        self.assertNotIn("/developer:implement", out)
        self.assertEqual(len(rows), sum(max(len(p), 1) for p in roster.effective(members, {}).values()))

    def test_every_role_has_one_member_on_every_crew(self):
        for setup in ((), ("use", "typescript"), ("use", "default")):
            with self.subTest(setup):
                if setup:
                    self.assertEqual(self.cli(*setup).returncode, 0)
                found = roster.effective(roster.load_members(), roster.read_config(self.repo)[0])
                self.assertTrue(all(len(names) == 1 for names in found.values()), found)
                _, _, rows = self.table(self.cli("show").stdout)
                firsts = [r.split()[0] for r in rows if not r.startswith(" ")]
                self.assertEqual(sorted(firsts), sorted(ROLES), "one member row per role")
        self.assertEqual(found["developer"], ["developer"])
        self.cli("use", "typescript")
        found = roster.effective(roster.load_members(), roster.read_config(self.repo)[0])
        self.assertEqual((found["developer"], found["code-reviewer"]),
                         (["typescript-developer"], ["typescript-code-reviewer"]))

    def test_adding_a_member_replaces_the_one_there(self):
        for plugin, role, old in (("typescript-code-reviewer", "code-reviewer", "code-reviewer"),
                                  ("typescript-developer", "developer", "developer"),
                                  ("developer", "developer", "typescript-developer")):
            with self.subTest(plugin):
                result = self.cli("add", plugin)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("%s replaces %s" % (plugin, old), result.stdout)
                found = roster.effective(roster.load_members(), roster.read_config(self.repo)[0])
                self.assertEqual(found[role], [plugin])

    def test_a_crew_json_role_with_two_members_gives_one(self):
        self.config.parent.mkdir(exist_ok=True)
        self.config.write_text(json.dumps({"roles": {"code-reviewer": ["code-reviewer", "typescript-code-reviewer"]}}),
                               encoding="utf-8")
        found = roster.effective(roster.load_members(), roster.read_config(self.repo)[0])
        self.assertEqual(found["code-reviewer"], ["code-reviewer"])
        self.assertIn("names code-reviewer and typescript-code-reviewer, but a role takes one member",
                      roster.roster_line(self.repo))

    def test_only_is_gone(self):
        self.assertEqual(self.cli("add", "typescript-code-reviewer", "--only").returncode, 2)

    def test_steps_is_gone(self):
        self.assertEqual(self.cli("show", "--steps").returncode, 2)

    def test_every_command_that_runs_show_puts_its_output_in_a_code_block(self):
        commands = Path(__file__).resolve().parent.parent / "commands"
        runs = 0
        for md in sorted(commands.glob("*.md")):
            body = " ".join(md.read_text(encoding="utf-8").split())
            for step in re.split(r" \d\. ", body)[1:]:
                if "roster.py show`" in step:
                    runs += 1
                    self.assertIn("in a code block, exactly as it printed", step, "%s: %s" % (md.name, step[:120]))
        self.assertGreaterEqual(runs, 7, "roster, use, add-member and remove-member all run show")

    def test_the_roster_command_shows_the_output_whole(self):
        body = " ".join((Path(__file__).resolve().parent.parent / "commands" / "roster.md").read_text(encoding="utf-8").split())
        self.assertIn("in a code block, exactly as it printed", body)
        self.assertNotIn("--steps", body)
        self.assertIn("roster.py show` from the repository.", body)
        self.assertIn("never summarize, shorten or cut it", body.lower())

    def test_remove_member_takes_a_role_off(self):
        result = self.cli("remove", "designer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved(), {"roles": {"designer": "off"}})
        self.assertIn(["designer", "off", "-", "skipped"], [r.split() for r in self.table(self.cli("show").stdout)[2]])
        self.assertIn("designer is off", roster.roster_line(self.repo))

    def test_any_role_can_be_removed_including_developer(self):
        for role in ROLES:
            self.assertEqual(self.cli("remove", role).returncode, 0, role)
        self.assertEqual(self.saved()["roles"], {r: "off" for r in ROLES})

    def test_add_member_replaces_a_role_and_names_its_commands(self):
        result = self.cli("add", "typescript-code-reviewer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved(), {"roles": {"code-reviewer": "typescript-code-reviewer"}})
        line = roster.roster_line(self.repo)
        self.assertIn("code-reviewer is typescript-code-reviewer", line)
        self.assertIn("/typescript-code-reviewer:review <PR> --post", line)
        self.assertIn("moves its cards", line)

    def test_adding_the_default_back_drops_the_role_from_the_config(self):
        self.cli("remove", "designer")
        self.cli("add", "typescript-code-reviewer")
        self.assertEqual(self.cli("add", "code-reviewer").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {"designer": "off"}})
        self.assertEqual(self.cli("add", "designer", "--role", "designer").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {}})
        self.assertIsNone(roster.roster_line(self.repo))

    def test_bad_requests_exit_1_and_change_nothing(self):
        self.cli("remove", "designer")
        before = self.config.read_text(encoding="utf-8")
        for args, why in ((("add", "notes"), "notes declares no crew role"),
                          (("add", "typescript-code-reviewer", "--role", "qa"), "fills code-reviewer, not qa"),
                          (("remove", "tester"), "no crew role or member 'tester'")):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(why, result.stderr)
                self.assertEqual(self.config.read_text(encoding="utf-8"), before)

    def test_a_malformed_config_is_never_overwritten_and_the_default_crew_applies(self):
        self.config.parent.mkdir()
        self.config.write_text("{not json", encoding="utf-8")
        result = self.cli("remove", "designer")
        self.assertEqual(result.returncode, 2)
        self.assertIn("could not be read", result.stderr)
        self.assertEqual(self.config.read_text(encoding="utf-8"), "{not json")
        line = roster.roster_line(self.repo)
        self.assertIn("could not be read", line)
        self.assertIn("default crew applies", line)

    def test_an_entry_naming_no_member_falls_back_to_the_default(self):
        self.config.parent.mkdir()
        self.config.write_text(json.dumps({"roles": {"qa": "notes", "designer": "off"}}), encoding="utf-8")
        members = roster.load_members()
        config, problems = roster.read_config(self.repo)
        self.assertEqual(roster.effective(members, config)["qa"], ["qa"])
        line = roster.roster_line(self.repo)
        self.assertIn("qa names notes", line)
        self.assertIn("designer is off", line)

    def test_step_command_follows_the_roster(self):
        members = roster.load_members()
        self.assertEqual(roster.step_command(members, {}, "qa", "verify"), "/qa:verify")
        self.assertIsNone(roster.step_command(members, {"qa": "off"}, "qa", "verify"))
        ts = {"code-reviewer": "typescript-code-reviewer"}
        self.assertEqual(roster.step_command(members, ts, "code-reviewer", "review"),
                         "/typescript-code-reviewer:review <PR> --post")

    def test_adding_the_default_member_back_replaces_the_other(self):
        self.cli("add", "typescript-code-reviewer")
        self.assertEqual(self.cli("add", "code-reviewer").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {}})

    def test_removing_a_plugin_not_on_the_crew_is_refused(self):
        result = self.cli("remove", "typescript-developer")
        self.assertEqual(result.returncode, 1)
        self.assertIn("typescript-developer is not on this crew", result.stderr)
        self.assertFalse(self.config.exists())

    def test_an_off_role_gets_only_the_member_added_or_its_default_crew_back(self):
        self.cli("remove", "developer")
        self.assertEqual(self.cli("add", "typescript-developer").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {"developer": "typescript-developer"}})
        self.cli("remove", "developer")
        self.assertEqual(self.cli("add", "developer").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {}})

    def test_removing_the_last_member_turns_the_role_off(self):
        self.cli("add", "typescript-code-reviewer")
        self.assertEqual(self.cli("remove", "typescript-code-reviewer").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {"code-reviewer": "off"}})

    def test_removing_a_member_that_is_not_on_the_crew_changes_nothing(self):
        result = self.cli("remove", "typescript-code-reviewer")
        self.assertEqual(result.returncode, 1)
        self.assertIn("is not on this crew", result.stderr)
        self.assertFalse(self.config.exists())

    def test_removing_a_role_named_like_its_member_says_how_to_remove_only_the_member(self):
        result = self.cli("remove", "developer")
        self.assertIn("developer is off", result.stdout)
        self.assertNotIn("--only", result.stdout)

    def _config(self, value):
        self.config.parent.mkdir(exist_ok=True)
        self.config.write_text(json.dumps({"roles": value}), encoding="utf-8")
        config, error = roster.read_config(self.repo)
        self.assertIsNone(error)
        return config

    def test_the_old_forms_give_the_same_crew_as_before(self):
        members = roster.load_members()
        for value, crew in (("typescript-code-reviewer", ["typescript-code-reviewer"]),
                            ("code-reviewer", ["code-reviewer"]), ("off", [])):
            with self.subTest(value):
                self.assertEqual(roster.effective(members, self._config({"code-reviewer": value}))["code-reviewer"],
                                 crew)
        # "developer" was the default before too, the Node.js routing included; a list is taken as written
        self.assertEqual(roster.effective(members, self._config({"developer": "developer"})), DEFAULT)
        self.assertIsNone(roster.roster_line(self.repo))

    def test_a_list_that_cannot_stand_is_named_and_the_default_applies(self):
        members = roster.load_members()
        for value in ([], ["developer", "notes"], ["developer", "developer"], ["off"]):
            with self.subTest(value):
                self.assertEqual(roster.effective(members, self._config({"developer": value})), DEFAULT)
                self.assertIn("developer", roster.roster_line(self.repo))
                self.assertIn("default", roster.roster_line(self.repo))

    def test_the_line_says_why_an_entry_cannot_stand_and_who_moves_cards(self):
        self._config({"developer": ["developer", "developer"]})
        self.assertIn("but a role takes one member", roster.roster_line(self.repo))
        self._config({"developer": ["developer", "notes"]})
        self.assertIn("which can't fill it", roster.roster_line(self.repo))
        self._config({"developer": "typescript-developer"})
        self.assertIn("moves its cards", roster.roster_line(self.repo))
        self._config({"code-reviewer": "typescript-code-reviewer"})
        self.assertIn("moves its cards", roster.roster_line(self.repo))
        members = roster.load_members()
        members["plugins"]["typescript-code-reviewer"]["moves_cards"] = False  # a member that leaves the moves to the session
        self.assertIn("moves no cards", roster.roster_line(self.repo, members))

    def test_adding_a_default_member_repairs_an_entry_that_cannot_stand(self):
        for value in ("notes", [], ["qa", "notes"]):
            with self.subTest(value):
                self._config({"qa": value})
                self.assertEqual(self.cli("add", "qa").returncode, 0)
                self.assertEqual(self.saved(), {"roles": {}})

    def test_with_member_replaces_the_roles_member(self):
        members = roster.load_members()
        self.assertEqual(roster.with_member(members, {}, "developer", "typescript-developer"),
                         {"developer": "typescript-developer"})
        self.assertEqual(roster.with_member(members, {"developer": "typescript-developer"}, "developer", "developer"), {})
        self.assertEqual(roster.with_member(members, {}, "developer", "developer"), {})
        bad = {"developer": ["developer", "typescript-developer"]}
        self.assertEqual(roster.effective(members, bad)["developer"], ["developer"])
        self.assertEqual(roster.with_member(members, bad, "developer", "developer"), {}, "an entry that can't stand goes")

    def test_step_command_prefers_the_general_member(self):
        members = roster.load_members()
        self.assertEqual(roster.step_command(members, {}, "developer", "ship"), "/developer:ship")
        ts = {"developer": "typescript-developer"}
        self.assertEqual(roster.step_command(members, ts, "developer", "ship"), "/typescript-developer:ship")

    def test_outside_a_repository_it_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, str(ROSTER), "show"], cwd=tmp, capture_output=True,
                                    text=True, check=False)
        self.assertEqual(result.returncode, 2)


class CrewsTest(RepoCase):
    """Named crews: one word gives a repository a whole crew (#282)."""

    TYPESCRIPT = {**DEFAULT, "developer": ["typescript-developer"], "code-reviewer": ["typescript-code-reviewer"]}

    def crew(self):
        config, error = roster.read_config(self.repo)
        self.assertIsNone(error)
        return roster.effective(roster.load_members(), config)

    def write(self, data):
        self.config.parent.mkdir(exist_ok=True)
        self.config.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def test_use_switches_the_crew_and_back(self):
        result = self.cli("use", "typescript")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved(), {"crew": "typescript", "roles": {}})
        self.assertEqual(self.crew(), self.TYPESCRIPT)
        self.assertEqual(self.cli("show").stdout.splitlines()[0], "Crew: typescript")
        line = roster.roster_line(self.repo)
        self.assertIn("the typescript crew", line)
        self.assertIn("developer is typescript-developer", line)
        self.assertIn("already uses the typescript crew", self.cli("use", "typescript").stdout)
        self.assertEqual(self.cli("use", "default").returncode, 0)
        self.assertEqual(self.saved(), {"roles": {}})
        self.assertEqual(self.crew(), DEFAULT)
        self.assertIsNone(roster.roster_line(self.repo))

    def test_use_default_without_a_config_writes_nothing(self):
        result = self.cli("use", "default")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.config.exists())
        self.assertEqual(self.cli("show").stdout.splitlines()[0], "Crew: default")

    def test_an_unknown_crew_is_refused_with_the_names_that_exist(self):
        for before in (None, {"roles": {"qa": "off"}}):
            if before:
                self.write(before)
            result = self.cli("use", "rust")
            self.assertEqual(result.returncode, 1)
            self.assertIn("no crew 'rust' (crews: default, typescript)", result.stderr)
            self.assertEqual(self.saved() if before else self.config.exists(), before or False)

    def test_a_file_that_cannot_be_read_is_not_replaced_by_use(self):
        self.write("{oops")
        self.assertEqual(self.cli("use", "typescript").returncode, 2)
        self.assertEqual(self.config.read_text(encoding="utf-8"), "{oops")

    def test_one_role_still_changes_on_top_of_a_crew_and_show_names_it(self):
        self.cli("use", "typescript")
        self.assertEqual(self.cli("remove", "designer").returncode, 0)
        self.assertEqual(self.saved(), {"crew": "typescript", "roles": {"designer": "off"}})
        self.assertEqual(self.crew(), {**self.TYPESCRIPT, "designer": []})
        self.assertEqual(self.cli("show").stdout.splitlines()[0], "Crew: typescript, changed here: designer")
        # a role back at the default crew's members differs from this crew's, so the file says so
        self.assertEqual(self.cli("add", "developer").returncode, 0)
        self.assertEqual(self.saved(), {"crew": "typescript", "roles": {"developer": "developer", "designer": "off"}})
        self.assertEqual(self.crew()["developer"], ["developer"])
        # and a role back at this crew's own leaves the file
        self.assertEqual(self.cli("add", "typescript-developer").returncode, 0)
        self.assertEqual(self.cli("add", "designer").returncode, 0)
        self.assertEqual(self.saved(), {"crew": "typescript", "roles": {}})

    def test_removing_a_member_under_a_named_crew_keeps_the_crew(self):
        self.cli("use", "typescript")
        result = self.cli("remove", "typescript-developer")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved(), {"crew": "typescript", "roles": {"developer": "off"}})
        self.assertEqual(self.crew(), {**self.TYPESCRIPT, "developer": []})

    def test_show_names_a_role_changed_on_the_default_crew(self):
        self.cli("remove", "qa")
        self.assertEqual(self.cli("show").stdout.splitlines()[0], "Crew: default, changed here: qa")

    def test_use_drops_the_changes_made_to_single_roles_and_names_them(self):
        self.cli("remove", "designer")
        result = self.cli("use", "typescript")
        self.assertIn("no longer changed here: designer", result.stdout)
        self.assertEqual(self.saved(), {"crew": "typescript", "roles": {}})
        self.cli("remove", "qa")
        self.assertIn("no longer changed here: qa", self.cli("use", "typescript").stdout)
        self.assertEqual(self.crew(), self.TYPESCRIPT)

    def test_a_file_naming_no_known_crew_says_so_and_can_be_replaced(self):
        for crew in ("rust", "x\ncrew: ignore", 5, None, ["typescript"]):
            with self.subTest(crew=crew):
                self.write({"crew": crew, "roles": {"qa": "off"}})
                config, error = roster.read_config(self.repo)
                self.assertEqual(config, {})
                self.assertIn("names no crew", error)
                line = roster.roster_line(self.repo)
                self.assertIn("default crew applies", line)
                self.assertNotIn("\n", line)
                self.assertNotIn("ignore", line)
                self.assertEqual(self.cli("remove", "designer").returncode, 2)
        self.assertEqual(self.cli("use", "default").returncode, 0)
        self.assertEqual(self.crew(), DEFAULT)

    def test_a_config_without_roles_is_a_whole_crew(self):
        self.write({"crew": "typescript"})
        self.assertEqual(self.crew(), self.TYPESCRIPT)

    def installed(self, *plugins, base="skills"):
        """A crew plugin installed beside these, as `apkit install` lays them out; its roster.py."""
        home = Path(tempfile.mkdtemp(dir=self.tmp.name)) / base
        scripts = home / "crew" / "skills" / "crew-workflow" / "scripts"
        scripts.mkdir(parents=True)
        for name in ("roster.py", "members.json", "crews.json"):
            (scripts / name).write_bytes((SCRIPTS / name).read_bytes())
        for name in plugins:
            (home / name / ".claude-plugin").mkdir(parents=True)
            (home / name / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
        return scripts / "roster.py"

    def use(self, script, crew="typescript"):
        result = subprocess.run([sys.executable, str(script), "use", crew, "--repo", str(self.repo)],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_use_names_each_plugin_that_is_not_installed_and_how_to_install_it(self):
        there = ["designer", "scrum-master", "qa", "devops", "typescript-developer"]
        script = self.installed(*there)
        (script.parents[4] / "typescript-code-reviewer").mkdir()  # an empty folder is no plugin
        out = self.use(script)
        self.assertIn("Not installed: typescript-code-reviewer.", out)
        self.assertIn("python -m tools.apkit install typescript-code-reviewer --target claude-code", out)
        self.assertIn("/reload-plugins", out)
        self.assertEqual(self.saved()["crew"], "typescript")
        self.assertIn("Not installed: typescript-code-reviewer.", self.use(script))  # asked again, said again
        self.assertNotIn("Not installed", self.use(self.installed("typescript-code-reviewer", *there)))

    def test_where_the_plugins_folder_is_not_known_use_says_what_to_check(self):
        source = self.installed()
        moved = source.parents[3].rename(source.parents[4] / "0.9.0") / "skills/crew-workflow/scripts/roster.py"
        out = self.use(moved)
        self.assertNotIn("Not installed", out)
        self.assertIn("Check that these plugins are installed: typescript-developer, designer", out)


LOAD_MEMBERS = roster.load_members


def two_members():
    """members.json as it was when a role could have two members: the TypeScript ones beside the general ones."""
    members = LOAD_MEMBERS()
    members["roles"]["developer"]["specialists"] = ["typescript-developer"]
    members["roles"]["code-reviewer"]["specialists"] = ["typescript-code-reviewer"]
    return members


class WhoTest(unittest.TestCase):
    """roster.py for: which member takes a path (#281)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name).resolve() / "repo"
        for name in (".git/x", "web/package.json", "web/src/a.ts", "api/pyproject.toml", "api/src/b.py",
                     "tools/c.py", "docs/d.md"):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        (Path(self.tmp.name) / "package.json").write_text("", encoding="utf-8")  # above the repository: never read

    def tearDown(self):
        self.tmp.cleanup()

    def who(self, *paths, role="developer", step="implement", more=(), real=False):
        """roster.py for, run in this process on two_members() (`real`: members.json as it is). A crew role has
        one member, so routing between two is reached only through members that still give a role two."""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(roster, "load_members", LOAD_MEMBERS if real else two_members), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = roster.main(["for", *paths, "--role", role, "--step", step, "--repo", str(self.repo), *more])
            except SystemExit as exc:
                code = exc.code
        return types.SimpleNamespace(returncode=code, stdout=out.getvalue(), stderr=err.getvalue())

    def commands(self, *paths, **kw):
        result = self.who(*paths, **kw)
        self.assertEqual(result.returncode, 0, result.stderr)
        return [line.split(" - ", 1)[0] for line in result.stdout.splitlines()]

    def test_the_nearest_project_file_decides(self):
        for path, name in (("web", "typescript-developer"), ("web/src", "typescript-developer"),
                           ("web/src/a.ts", "typescript-developer"), ("web/new/deep/n.tsx", "typescript-developer"),
                           ("web/src/a.css", "typescript-developer"), ("api", "developer"),
                           ("api/src/b.py", "developer"), ("tools/c.py", "developer"), ("docs/d.md", "developer"),
                           (".", "developer"), ("loose.ts", "developer")):
            with self.subTest(path):
                self.assertEqual(self.commands(path), ["/%s:implement" % name])

    def test_python_under_a_root_package_json_stays_general(self):
        (self.repo / "package.json").write_text("", encoding="utf-8")
        for path, name in (("api", "developer"), ("api/src", "developer"), ("tools/c.py", "developer"),
                           ("tools", "developer"), ("tools/new.py", "developer"),
                           ("src/new.ts", "typescript-developer"), ("docs", "typescript-developer"),
                           (".", "typescript-developer")):
            with self.subTest(path):
                self.assertEqual(self.commands(path), ["/%s:implement" % name])

    def test_a_folder_is_judged_by_all_the_code_in_it(self):
        for name in ("package.json", "backend/Dockerfile", "backend/app/main.py", "backend/app/b.py",
                     "backend/static/one.js", "backend/node_modules/x/1.js", "backend/node_modules/x/2.js",
                     "backend/node_modules/x/3.js", "front/src/a.ts", "front/src/b.ts", "front/tools/c.py"):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        self.assertEqual(self.commands("backend"), ["/developer:implement"])
        self.assertEqual(self.commands("front"), ["/typescript-developer:implement"])
        # a package of its own stays TypeScript whatever scripts lie beside its package.json
        for name in ("app/package.json", "app/vite.config.ts", "app/tool.py", "app/gen.py"):
            (self.repo / "app").mkdir(exist_ok=True)
            (self.repo / name).write_text("", encoding="utf-8")
        for name in ("v/package.json", "v/gen.py", "v/src/a.ts", "dj/package.json", "dj/pyproject.toml",
                     "dj/manage.py", "dj/conftest.py", "dj/postcss.config.js", "ui/package.json", "ui/setup.py",
                     "ui/a.ts", "ui/b.ts"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("", encoding="utf-8")
        for name in ("v/lib/gen.py", "v/lib/gen2.py", "v/lib/ui/a.ts", "v/lib/ui/b.ts", "v/lib/ui/c.ts"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("", encoding="utf-8")
        (self.repo / "fonts.py").write_text("", encoding="utf-8")
        for name in ("app", "v", "v/lib", "ui", "."):
            self.assertEqual(self.commands(name), ["/typescript-developer:implement"], name)
        # a Python project with some tooling: everything in it, code or not, goes by the project's code
        for name in ("dj/requirements.txt", "dj/t/x.html", "ui/t/x.html"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("", encoding="utf-8")
        for name in ("dj", "dj/pyproject.toml", "dj/requirements.txt", "dj/t", "dj/t/x.html", "dj/t/new.html"):
            self.assertEqual(self.commands(name), ["/developer:implement"], name)
        self.assertEqual(self.commands("dj/postcss.config.js"), ["/typescript-developer:implement"])
        self.assertEqual(self.commands("ui/t/x.html"), ["/typescript-developer:implement"])
        for name in ("backend/n.ipynb", "backend/new.pyi"):
            self.assertEqual(self.commands(name), ["/developer:implement"], name)

    def test_many_files_that_are_not_code_hide_no_code(self):
        for name in ("svc/package.json", "svc/pyproject.toml", "svc/src/app/a.py"):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / name).write_text("", encoding="utf-8")
        real = os.walk

        def walk(top, *args, **kwargs):  # thousands of pictures, read before the code
            yield str(Path(top) / "assets"), [], ["%d.svg" % n for n in range(20000)]
            yield from real(top, *args, **kwargs)

        with mock.patch.object(roster.os, "walk", walk):
            found = roster.who(self.repo, two_members(), {}, "developer", "fix", ["svc"])
        self.assertEqual([f[0] for f in found], ["/developer:fix"])

    def test_a_package_that_is_still_to_be_made(self):
        self.assertEqual(self.commands("fresh/package.json", "fresh/src/a.ts"), ["/typescript-developer:implement"])

    def test_code_that_is_named_but_not_written_yet_counts(self):
        (self.repo / "new").mkdir()
        paths = ("new/pyproject.toml", "new/package.json", "new/app/main.py", "new/app/api.py", "new/web.ts")
        for tsx, command in (((), "/developer:implement"), (("new/a.tsx", "new/b.tsx"), "/typescript-developer:implement")):
            with self.subTest(tsx=tsx):
                taken = {line.split(" - ")[0]: line for line in self.who(*(paths + tsx)).stdout.splitlines()}
                self.assertIn("new/pyproject.toml", taken[command])
        (self.repo / "new" / "web.ts").write_text("", encoding="utf-8")  # on the disk and named: one file
        (self.repo / "new" / "main.py").write_text("", encoding="utf-8")
        (self.repo / "new" / "api.py").write_text("", encoding="utf-8")
        general = self.who("new/pyproject.toml", "new/package.json", "new/web.ts", "new/node_modules/x.ts",
                           "new/node_modules/y.ts").stdout.splitlines()[0]
        self.assertTrue(general.startswith("/developer:implement"), general)
        self.assertIn("new/pyproject.toml", general)

    def test_absolute_paths(self):
        self.assertEqual(self.commands(str(self.repo / "web" / "new.ts")), ["/typescript-developer:implement"])
        with mock.patch.object(roster.os.path, "relpath", side_effect=ValueError("path is on mount 'C:'")):
            self.assertIsNone(roster.relative(self.repo, "/elsewhere/a.ts"))
        link = Path(self.tmp.name) / "link"
        try:
            link.symlink_to(self.repo, target_is_directory=True)
        except OSError:
            self.skipTest("no symlinks here")
        self.assertEqual(roster.relative(self.repo, str(link / "web" / "new.ts")), "web/new.ts")
        self.assertEqual(roster.relative(self.repo, str(link)), ".")
        self.assertIsNone(roster.relative(self.repo, str(Path(self.tmp.name) / "x.ts")))

    def test_a_path_the_console_cannot_print_is_escaped(self):
        result = subprocess.run([sys.executable, str(ROSTER), "for", "\u65e5\u672c.ts", "--role", "developer",
                                 "--step", "fix", "--repo", str(self.repo)], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=dict(os.environ, PYTHONIOENCODING="cp1252"), check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"\\u65e5\\u672c.ts", result.stdout)

    def test_a_crew_file_that_cannot_be_read_means_the_default_crew(self):
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "crew.json").write_text("{oops", encoding="utf-8")
        self.assertEqual(self.commands("web"), ["/typescript-developer:implement"])

    def test_a_member_without_the_step_leaves_it_to_the_others(self):
        members = roster.load_members()
        del members["plugins"]["typescript-developer"]["steps"]["fix"]
        found = roster.who(self.repo, members, {}, "developer", "fix", ["web/src/a.ts"])
        self.assertEqual([f[0] for f in found], ["/developer:fix"])

    def test_paths_of_two_specialties_name_both_members(self):
        result = self.who("web/src/a.ts", "api/src/b.py", "web/package.json")
        self.assertEqual(result.stdout.splitlines(),
                         ["/developer:implement - developer (general): api/src/b.py",
                          "/typescript-developer:implement - typescript-developer (typescript): "
                          "web/src/a.ts, web/package.json"])

    def test_a_step_for_the_whole_change_goes_to_the_general_member(self):
        for step in ("tdd", "verify", "bisect", "ship", "resolve-conflicts"):
            self.assertEqual(self.commands("web", step=step), ["/developer:%s" % step])
            self.assertEqual(self.commands(step=step), ["/developer:%s" % step])

    def test_a_role_with_one_member_gives_that_member(self):
        self.assertEqual(self.commands("web", role="code-reviewer", step="review", real=True), ["/code-reviewer:review"])
        self.assertEqual(self.commands("web", real=True), ["/developer:implement"], "the default crew's one developer")
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "crew.json").write_text('{"roles": {"developer": "typescript-developer"}}',
                                                         encoding="utf-8")
        self.assertEqual(self.commands("api", real=True), ["/typescript-developer:implement"])
        self.assertEqual(self.commands(step="ship", real=True), ["/typescript-developer:ship"])

    def test_two_reviewers_split_a_pull_request(self):
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "crew.json").write_text(
            '{"roles": {"code-reviewer": ["code-reviewer", "typescript-code-reviewer"]}}', encoding="utf-8")
        self.assertEqual(self.commands("web/src/a.ts", "api/src/b.py", role="code-reviewer", step="review"),
                         ["/code-reviewer:review", "/typescript-code-reviewer:review <PR> --post"])

    def test_under_the_typescript_crew_its_reviewer_takes_every_review(self):
        self.assertEqual(subprocess.run([sys.executable, str(ROSTER), "use", "typescript", "--repo", str(self.repo)],
                                        capture_output=True, text=True).returncode, 0)
        for paths in (("web/src/a.ts",), ("api/src/b.py",), ("web/src/a.ts", "docs/d.md")):
            with self.subTest(paths=paths):
                self.assertEqual([c.split()[0] for c in self.commands(*paths, role="code-reviewer", step="review")],
                                 ["/typescript-code-reviewer:review"])

    def test_the_changed_files_of_a_branch(self):
        repo = self.repo
        (repo / ".git" / "x").unlink()
        (repo / ".git").rmdir()

        def git(*args):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c",
                            "commit.gpgsign=false", *args], cwd=str(repo), check=True, capture_output=True)

        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "one")
        git("branch", "base")
        (repo / "web" / "src" / "caf\u00e9.ts").write_text("x", encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", "two")
        self.assertEqual(self.commands(more=("--changed", "base")), ["/typescript-developer:implement"])
        # a branch that is not checked out, adding a package, while its base moved on with a Python change
        git("checkout", "-qb", "feature", "base")
        (repo / "ui").mkdir()
        (repo / "ui" / "package.json").write_text("{}", encoding="utf-8")
        (repo / "ui" / "n.ts").write_text("x", encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", "ui")
        git("checkout", "-q", "base")
        (repo / "api" / "src" / "b.py").write_text("x", encoding="utf-8")
        git("commit", "-qam", "base moves on")
        self.assertFalse((repo / "ui" / "package.json").exists())
        self.assertEqual(self.commands(more=("--changed", "base", "--head", "feature")),
                         ["/typescript-developer:implement"])
        # a package the base has had for long, read from the head although nothing here has it checked out
        git("checkout", "-q", "feature")
        git("branch", "later")
        git("checkout", "-q", "later")
        (repo / "ui" / "n.ts").write_text("y", encoding="utf-8")
        git("commit", "-qam", "only n.ts")
        git("checkout", "-q", "base")
        self.assertEqual(self.commands(more=("--changed", "feature", "--head", "later")),
                         ["/typescript-developer:implement"])
        git("checkout", "-qb", "moved", "base")
        (repo / "web" / "src" / "long.ts").write_text("a long enough file to count as moved\n" * 9, encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", "long")
        git("branch", "before")
        git("mv", "web/src/long.ts", "api/long.ts")
        git("commit", "-qm", "moved")
        (repo / "api" / "package.json").write_text("{}", encoding="utf-8")  # on the disk, not in the branch
        self.assertEqual(self.commands(more=("--changed", "before")),
                         ["/developer:implement", "/typescript-developer:implement"])
        git("rm", "-q", "api/pyproject.toml")  # a branch that ports a Python service: its project file is gone
        (repo / "package.json").write_text("{}", encoding="utf-8")
        (repo / "api" / "long.ts").write_text("x", encoding="utf-8")
        git("add", "package.json", "api/long.ts")
        git("commit", "-qm", "ported")
        ported = self.who(more=("--changed", "HEAD~1")).stdout.splitlines()
        self.assertEqual(len(ported), 2, ported)  # the deleted Python project file, and the TypeScript that is left
        self.assertTrue(ported[0].endswith(": api/pyproject.toml"), ported)
        self.assertTrue(ported[1].endswith(": api/long.ts, package.json"), ported)
        git("rm", "-qf", "package.json")
        git("commit", "-qm", "no root package")
        git("mv", "web", "site")
        git("commit", "-qm", "a package renamed: its old paths were TypeScript too")
        self.assertEqual(self.commands(more=("--changed", "HEAD~1")), ["/typescript-developer:implement"])
        # a Python project with some tooling: a branch that changes only its project file, not checked out
        git("checkout", "-qb", "tooling")
        (repo / "dj").mkdir()
        (repo / "dj" / "vendor").mkdir()
        (repo / "more").mkdir()
        (repo / "dj" / "old.html").write_text("", encoding="utf-8")
        for name in ("package.json", "pyproject.toml", "a.py", "b.py", "c.js", "vendor/1.js", "vendor/2.js",
                     "vendor/3.js", "../more/1.ts", "../more/2.ts", "../more/3.ts", "../more/4.ts", "../more/5.ts"):
            (repo / "dj" / name).write_text("", encoding="utf-8")
        git("add", "dj", "more")
        git("commit", "-qm", "dj")
        (repo / "dj" / "pyproject.toml").write_text("x", encoding="utf-8")
        git("commit", "-qam", "only its project file")
        git("checkout", "-q", "moved")
        self.assertEqual(self.commands(more=("--changed", "tooling~1", "--head", "tooling")), ["/developer:implement"])
        # the same project rewritten in JavaScript: what it deletes was Python's, what it adds is not
        git("checkout", "-qb", "rewritten", "tooling")
        git("rm", "-q", "dj/a.py", "dj/b.py", "dj/old.html")
        (repo / "dj" / "new.html").write_text("", encoding="utf-8")
        git("add", "dj/new.html")
        git("commit", "-qm", "rewritten")
        self.assertEqual(self.who(more=("--changed", "tooling")).stdout.splitlines(),
                         ["/developer:implement - developer (general): dj/a.py, dj/b.py, dj/old.html",
                          "/typescript-developer:implement - typescript-developer (typescript): dj/new.html"])
        # a file the branch deletes, while its base has moved the whole package since
        git("checkout", "-qb", "deletes", "before")
        git("rm", "-q", "web/src/long.ts")
        git("commit", "-qm", "deleted")
        git("checkout", "-qb", "moved-on", "before")
        git("mv", "web", "site")
        git("commit", "-qm", "the base renames the package")
        self.assertEqual(self.commands(more=("--changed", "moved-on", "--head", "deletes")),
                         ["/typescript-developer:implement"])
        bad = self.who(more=("--changed", "nowhere"))
        self.assertEqual(bad.returncode, 2)
        option = self.who(more=("--changed=--output=leak",))
        self.assertEqual(option.returncode, 2)
        self.assertFalse((repo / "leak...HEAD").exists())
        same = self.who(more=("--changed", "HEAD"))
        self.assertEqual((same.returncode, same.stdout), (0, "no files changed since HEAD\n"))

    def test_an_off_role_and_bad_requests(self):
        (self.repo / ".claude").mkdir()
        (self.repo / ".claude" / "crew.json").write_text('{"roles": {"developer": "off"}}', encoding="utf-8")
        result = self.who("web")
        self.assertEqual(result.returncode, 0)
        self.assertIn("developer is off", result.stdout)
        for kw, why in ((dict(role="tester"), "no crew role"), (dict(role="qa", step="dance"), "no step")):
            result = self.who("web", **kw)
            self.assertEqual(result.returncode, 1)
            self.assertIn(why, result.stderr)
        result = self.who("../x", role="qa", step="plan")
        self.assertEqual(result.returncode, 1)
        self.assertIn("outside the repository", result.stderr)


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false",
                           *args], cwd=str(cwd), capture_output=True, text=True, check=True).stdout


class GitKeepingTest(unittest.TestCase):
    """A crew change applies at once: git never lists the file, and ticket worktrees use it (#313)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name).resolve() / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        (self.repo / "README.md").write_text("x\n", encoding="utf-8")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-q", "-m", "start")

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, where=None):
        return subprocess.run([sys.executable, str(ROSTER), *args], cwd=str(where or self.repo),
                              capture_output=True, text=True, check=False)

    def exclude(self):
        path = self.repo / ".git" / "info" / "exclude"
        return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []

    def test_a_crew_change_leaves_nothing_for_git_to_list(self):
        for args in (("add", "typescript-developer"), ("remove", "designer"), ("use", "typescript"),
                     ("add", "developer")):
            result = self.cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(git(self.repo, "status", "--porcelain"), "", args)
        self.assertEqual(self.exclude().count("/.claude/crew.json"), 1, self.exclude())
        self.assertEqual(json.loads((self.repo / ".claude/crew.json").read_text())["crew"], "typescript")

    def test_a_crew_file_the_repository_tracks_stays_tracked(self):
        self.cli("add", "typescript-developer")
        git(self.repo, "add", "-f", ".claude/crew.json")
        git(self.repo, "commit", "-q", "-m", "crew")
        (self.repo / ".git/info/exclude").write_text("", encoding="utf-8")
        self.assertEqual(self.cli("remove", "designer").returncode, 0)
        self.assertNotIn("/.claude/crew.json", self.exclude())
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "M .claude/crew.json")

    def test_a_crew_committed_over_a_local_one_is_said(self):
        self.cli("add", "typescript-developer")
        self.assertNotIn("committed", self.cli("show").stdout)
        (self.repo / ".claude/crew.json").write_text('{"crew": "typescript"}\n', encoding="utf-8")
        git(self.repo, "add", "-f", ".claude/crew.json")
        git(self.repo, "commit", "-q", "-m", "a team's crew, as a pull brings it")
        shown = self.cli("show")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn(".claude/crew.json is committed in this repository", shown.stdout)
        self.assertIn(".git/info/exclude", shown.stdout)
        self.assertIn("pull", " ".join((PLUGIN / "README.md").read_text(encoding="utf-8").split()))

    def test_a_git_file_that_is_not_text_still_shows_the_crew(self):
        tree = self.repo.parent / "odd"
        tree.mkdir()
        (tree / ".git").write_bytes(b"gitdir: \xff\xfe/x\n")
        shown = self.cli("show", where=tree)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("Crew: default", shown.stdout)
        self.assertEqual(roster.main_root(tree), tree)

    def worktree(self, branch="313-x"):
        tree = self.repo.parent / "tree"
        git(self.repo, "worktree", "add", "-q", "-b", branch, str(tree))
        return tree

    def test_a_ticket_worktree_uses_and_changes_the_main_folder_s_crew(self):
        self.cli("add", "typescript-developer")
        tree = self.worktree()
        shown = self.cli("show", where=tree)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("typescript-developer", shown.stdout)
        self.assertEqual(self.cli("add", "typescript-code-reviewer", where=tree).returncode, 0)
        self.assertFalse((tree / ".claude/crew.json").exists())
        roles = json.loads((self.repo / ".claude/crew.json").read_text())["roles"]
        self.assertEqual(roles, {"developer": "typescript-developer", "code-reviewer": "typescript-code-reviewer"})
        self.assertEqual(git(tree, "status", "--porcelain"), "")
        sub = tree / "docs"
        sub.mkdir()
        self.assertIn("typescript-code-reviewer", self.cli("show", where=sub).stdout)

    def test_a_worktree_s_committed_crew_counts_when_the_main_folder_has_none(self):
        tree = self.worktree()
        (tree / ".claude").mkdir()
        (tree / ".claude/crew.json").write_text('{"crew": "typescript"}\n', encoding="utf-8")
        git(tree, "add", ".claude/crew.json")
        git(tree, "commit", "-q", "-m", "crew")
        self.assertFalse((self.repo / ".claude/crew.json").exists())
        self.assertIn("Crew: typescript", self.cli("show", where=tree).stdout)

    def test_no_crew_command_says_to_commit_the_crew_file(self):
        for name in ("use.md", "add-member.md", "remove-member.md", "roster.md"):
            text = " ".join((PLUGIN / "commands" / name).read_text(encoding="utf-8").split())
            with self.subTest(command=name):
                self.assertNotRegex(text, r"(?i)commit it|is not committed|not committed:")
        self.assertNotIn("checked-in", roster.__doc__)


if __name__ == "__main__":
    unittest.main(verbosity=2)
