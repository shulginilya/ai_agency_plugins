#!/usr/bin/env python3
"""Reading the plugins repo into registry records (#255). No database is needed here: what the seed writes
is tested in test_postgres.py."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
ROOT = PLUGIN.parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "registry" / "scripts"
for folder in (SCRIPTS, Path(__file__).resolve().parent, ROOT):
    sys.path.insert(0, str(folder))
import fixture_repo as fixture  # noqa: E402
import registry  # noqa: E402
import seed  # noqa: E402
from tools.apkit import frontmatter  # noqa: E402


class SourceTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(tmp), True)
        self.root = fixture.make(tmp / "repo")

    def refused(self, *parts):
        with self.assertRaises(seed.SourceError) as caught:
            seed.collect(self.root)
        for part in parts:
            self.assertIn(part, str(caught.exception))
        return str(caught.exception)

    def test_every_resource_is_read_and_the_template_is_not(self):
        found = seed.collect(self.root)
        self.assertEqual(sorted(found["skill"]), ["building", "crew-workflow", "other-testing", "testing", "tickets"])
        self.assertEqual(found["skill"]["building"], {"name": "building", "description": "Does a thing.",
                                                      "license": "MIT", "version": "0.1.0"})
        self.assertEqual(sorted(found["agent"]), ["checker", "implementer"])
        self.assertEqual(found["agent"]["implementer"], {
            "name": "implementer", "description": "Does one pass: reads only.", "model": "sonnet",
            "tools": ["Read", "Grep"]})

    def test_a_role_has_its_members_skills_shared_ones_included_and_agents(self):
        found = seed.collect(self.root)
        self.assertEqual(found["role"]["developer"], {
            "name": "developer", "title": "Developer", "description": "The developer plugin.",
            "skills": ["building", "tickets"], "agents": ["implementer"]})
        self.assertEqual(found["crew"]["default"]["roles"], [{"role": "developer", "member": "developer"},
                                                             {"role": "qa", "member": "qa"}])

    def test_the_repos_roster_replaces_a_member_and_turns_a_role_off(self):
        fixture.roster(self.root, {"qa": "other-qa", "developer": "off"})
        found = seed.collect(self.root)
        self.assertEqual(found["crew"]["default"]["roles"], [{"role": "qa", "member": "other-qa"}])
        self.assertEqual(found["role"]["qa"]["skills"], ["other-testing"])
        self.assertEqual(found["role"]["qa"]["agents"], ["checker"])
        self.assertIn("developer", found["role"])  # still a role, only not on this crew

    def filled(self, crew="default"):
        out = {}
        for entry in seed.collect(self.root)["crew"][crew]["roles"]:
            out.setdefault(entry["role"], []).append(entry["member"])
        return out

    def test_each_member_has_its_own_specialty_skills_and_agents(self):
        fixture.specialist(self.root)
        found = seed.collect(self.root)
        self.assertEqual(sorted(found["member"]), ["developer", "other-qa", "qa", "ts-developer"])
        self.assertEqual(found["member"]["developer"], {
            "name": "developer", "role": "developer", "specialty": "general", "description": "The developer plugin.",
            "skills": ["building", "tickets"], "agents": ["implementer"]})
        self.assertEqual(found["member"]["ts-developer"], {
            "name": "ts-developer", "role": "developer", "specialty": "typescript",
            "description": "The ts-developer plugin.", "skills": ["typing"], "agents": ["typist"]})
        self.assertEqual(found["member"]["other-qa"]["specialty"], "general")
        # the role has what its member on the default crew uses, and that member's description
        self.assertEqual(found["role"]["developer"]["skills"], ["building", "tickets"])
        self.assertEqual(found["role"]["developer"]["agents"], ["implementer"])
        self.assertEqual(found["role"]["developer"]["description"], "The developer plugin.")

    def test_every_named_crew_is_read(self):
        fixture.specialist(self.root)
        self.assertEqual(self.filled(), {"developer": ["developer"], "qa": ["qa"]})
        self.assertEqual(self.filled("typescript"), {"developer": ["ts-developer"], "qa": ["qa"]})
        self.assertEqual({name: crew["description"] for name, crew in seed.collect(self.root)["crew"].items()},
                         {"default": "Everyone.", "typescript": "For TypeScript."})

    def test_the_repos_roster_changes_only_the_crew_it_names(self):
        fixture.specialist(self.root)
        fixture.roster(self.root, {"qa": "other-qa"}, crew="typescript")
        self.assertEqual(self.filled(), {"developer": ["developer"], "qa": ["qa"]})
        self.assertEqual(self.filled("typescript"), {"developer": ["ts-developer"], "qa": ["other-qa"]})
        self.assertEqual(seed.collect(self.root)["role"]["qa"]["skills"], ["testing", "tickets"])
        fixture.write(self.root / ".claude/crew.json", '{"crew": "typescript"}')
        self.assertEqual(self.filled("typescript")["qa"], ["qa"])

    def test_a_roster_names_a_role_s_one_member(self):
        fixture.specialist(self.root)
        for value, names in ((["developer"], ["developer"]), ("developer", ["developer"]),
                             (["ts-developer"], ["ts-developer"]), ("ts-developer", ["ts-developer"])):
            with self.subTest(value=value):
                fixture.roster(self.root, {"developer": value})
                self.assertEqual(self.filled()["developer"], names)
        fixture.roster(self.root, {"developer": "ts-developer"})
        self.assertEqual(seed.collect(self.root)["role"]["developer"]["description"], "The ts-developer plugin.")

    def test_a_crew_that_cannot_stand_is_refused_naming_its_place(self):
        fixture.specialist(self.root)
        for role, value, why in (("qa", ["qa", "other-qa"], "a role takes one member"),
                                 ("developer", ["developer", "ts-developer"], "a role takes one member"),
                                 ("qa", [], "not a plugin"), ("qa", ["qa", "developer"], "not a plugin"),
                                 ("qa", ["qa", 5], "not a plugin"), ("qa", "nobody", "not a plugin"),
                                 ("qa", ["qa", "off"], "not a plugin")):
            with self.subTest(value=value):
                fixture.roster(self.root, {role: value})
                self.refused(".claude/crew.json: /roles/%s: %s" % (role, why))
        for name in ("rust", 5, None, ["default"]):
            fixture.roster(self.root, {}, crew=name)
            self.refused(".claude/crew.json: /crew: no such crew")
        (self.root / ".claude/crew.json").unlink()
        for data, place in (([], "/: expected"), ({"a": 5}, "/a: expected"), ({"a": {}}, "/a/roles: expected"),
                            ({"a": {"roles": {"qa": "developer"}}}, "/a/roles/qa: not a plugin"),
                            ({"a": {"roles": {"cook": "off"}}}, "/a/roles/cook: no such role"),
                            ({"A B": {"roles": {}}}, "/A B/name: "),
                            ({"a": {"roles": {}, "description": 5}}, "/a/description: ")):
            with self.subTest(crews=data):
                fixture.crews(self.root, data)
                self.refused("crew-workflow/scripts/crews.json: " + place)

    def test_a_member_that_cannot_stand_is_refused(self):
        fixture.specialist(self.root)
        fixture.manifest(self.root, "ts-developer", crew={"role": "developer", "specialty": "Type Script"})
        self.refused("plugins/ts-developer/plugin.json: /specialty: ")
        fixture.specialist(self.root)
        for more, place in (("ts-developer", "/specialists: expected"), (["qa"], "/specialists: a role takes one member"),
                            (["ts-developer"], "/specialists: a role takes one member")):
            with self.subTest(more=more):
                data = json.loads(json.dumps(fixture.MEMBERS))
                data["roles"]["developer"]["specialists"] = more
                fixture.members(self.root, data)
                self.refused("members.json: /roles/developer" + place)

    def test_a_roster_naming_an_unknown_role_or_member_is_refused(self):
        for roles, field in (({"cook": "off"}, "/roles/cook"), ({"qa": "developer"}, "/roles/qa"), ([], "/roles"),
                             ({"qa": 5}, "/roles/qa")):
            with self.subTest(roles=roles):
                fixture.roster(self.root, roles)
                self.refused(".claude/crew.json", field)

    def test_an_invalid_file_is_refused_naming_the_file_and_the_field(self):
        fixture.write(self.root / "plugins/qa/skills/testing/SKILL.md", "---\nname: testing\n---\n")
        fixture.skill(self.root, "developer", "building", version="1" * 65)
        message = self.refused("plugins/qa/skills/testing/SKILL.md", "/description",
                               "plugins/developer/skills/building/SKILL.md", "/version")
        self.assertNotIn(str(self.root), message)

    def test_a_file_that_cannot_be_read_is_refused_by_name(self):
        for path, text in (("plugins/qa/plugin.json", "{"), ("plugins/qa/plugin.json", "[]"),
                           ("plugins/qa/skills/testing/SKILL.md", "no frontmatter"),
                           ("plugins/qa/skills/testing/SKILL.md", "---\nname: testing\n"),
                           ("plugins/qa/skills/testing/SKILL.md", "---\nname: testing\ndescription: >\n  x\n---\n"),
                           ("plugins/other-qa/agents/checker.md", "---\nname: checker\n---\n"),
                           (".claude/crew.json", "{")):
            with self.subTest(path=path, text=text):
                target = self.root / path
                before = target.read_bytes() if target.exists() else None
                fixture.write(target, text)
                self.refused(path)
                target.unlink() if before is None else target.write_bytes(before)
        (self.root / "plugins/qa/plugin.json").write_bytes(b"\xff\xfe{")
        self.refused("plugins/qa/plugin.json")

    def test_a_value_that_cannot_be_read_is_refused_naming_its_field(self):
        path = "plugins/qa/skills/testing/SKILL.md"
        for lines, field in (("description: >\n  x\n", "/description: "), ('description: "\\x41"\n', "/description: "),
                             ("description: 'x\n", "/description: "),
                             ("description: x\nlicense: %s%s\n" % ("[" * 2000, "]" * 2000), "/license: "),
                             ('description: x\nmetadata:\n  version: "1\n', "/metadata/version: "),
                             ("description: x\nmetadata:\n  version: 1\n  up:\n    version: 2\n", "/metadata: "),
                             ('description: x\nmetadata: "0.1"\n', "/metadata: expected an object"),
                             ("description: x\nmetadata:\n  - version: 1\n", "/metadata: expected an object")):
            with self.subTest(lines=lines):
                fixture.write(self.root / path, "---\nname: testing\n%s---\n" % lines)
                self.assertNotIn("char ", self.refused("%s: %s" % (path, field)))

    def test_a_comment_after_a_quoted_value_is_not_part_of_it(self):
        self.assertEqual(seed.frontmatter("---\na: \"1\" # x\nb: 'it''s' # y\nc: z # w\n---\n"),
                         {"a": "1", "b": "it's", "c": "z"})

    def test_a_tool_keeps_the_commas_in_its_parentheses(self):
        fixture.write(self.root / "plugins/qa/agents/runner.md",
                      "---\nname: runner\ndescription: Runs.\ntools: Bash(a, f(b), c), Read\n---\n")
        self.assertEqual(seed.collect(self.root)["agent"]["runner"]["tools"], ["Bash(a, f(b), c)", "Read"])
        self.assertEqual(seed.frontmatter('---\ntools: [Bash(a, b), "Read"]\n---\n'), {"tools": ["Bash(a, b)", "Read"]})

    def test_a_parenthesis_or_comma_in_quotes_does_not_count(self):
        for tools, expected in (('Bash(echo "(":*), Read', ['Bash(echo "(":*)', "Read"]),
                                ("Bash(echo ')', x), Read", ["Bash(echo ')', x)", "Read"]),
                                ('Bash(grep "a\\"(b":*), Read', ['Bash(grep "a\\"(b":*)', "Read"]),
                                ("Bash(tr '\\' x), Read", ["Bash(tr '\\' x)", "Read"]),
                                ("Bash(echo don't), Read", ["Bash(echo don't)", "Read"])):
            with self.subTest(tools=tools):
                fixture.write(self.root / "plugins/qa/agents/runner.md",
                              "---\nname: runner\ndescription: Runs.\ntools: %s\n---\n" % tools)
                self.assertEqual(seed.collect(self.root)["agent"]["runner"]["tools"], expected)
        self.assertEqual(seed.frontmatter("---\ntools: ['a, b', \"c]\", d] # [x]\n---\n"), {"tools": ["a, b", "c]", "d"]})

    def test_only_tools_need_their_parentheses_and_quotes_in_pairs(self):
        self.assertEqual(
            seed.frontmatter("---\na: [a (b, c]\nb: [a), b]\nc: [the \"x, y]\nd: ['x, (y', z]\nm:\n  tools: [a (b, c]\n---\n"),
            {"a": ["a (b", "c"], "b": ["a)", "b"], "c": ['the "x', "y"], "d": ["x, (y", "z"],
             "m": {"tools": ["a (b", "c"]}})
        self.assertEqual(seed.frontmatter('---\na: [z, "x, y"]\n---\n'), {"a": ["z", "x, y"]})
        for bad in ("['a, b]", "[a, [b]]", "[a, b"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "^/a: "):
                seed.frontmatter("---\na: %s\n---\n" % bad)

    def test_tools_that_cannot_be_told_apart_are_refused(self):
        for tools in ("Bash(a, Read, Grep", "Bash(a)), Read", "a), (b", 'Bash(echo "x), Read', 'Read, "Grep', "[Bash(a, Read]", "[a, b", "[a] b",
                      "[a, [b]]", "\n  - - Read", "\n  - [a, b]", "\n  -  - Read"):
            with self.subTest(tools=tools):
                fixture.write(self.root / "plugins/qa/agents/runner.md",
                              "---\nname: runner\ndescription: Runs.\ntools: %s\n---\n" % tools)
                self.refused("agents/runner.md: /tools")
        with self.assertRaisesRegex(ValueError, "a list inside a list"):
            seed.frontmatter("---\ntools: [a, [b]]\n---\n")

    def test_a_value_that_is_only_a_comment_is_empty(self):
        self.assertEqual(seed.frontmatter("---\nmodel: # inherit\nmetadata: # note\n  version: 1 # one\n  up: # none\n---\n"),
                         {"model": None, "metadata": {"version": "1", "up": None}})
        fixture.write(self.root / "plugins/qa/agents/runner.md",
                      "---\nname: runner\ndescription: Runs.\nmodel: # inherit\n---\n")
        self.assertNotIn("model", seed.collect(self.root)["agent"]["runner"])

    def test_blocks_may_be_indented_differently(self):
        self.assertEqual(seed.frontmatter("---\ntools:\n- a\nm:\n    x: 1\n---\n"), {"tools": ["a"], "m": {"x": "1"}})

    def test_a_member_whose_name_the_registry_refuses_is_named_where_it_is_given(self):
        fixture.manifest(self.root, "Bad_QA", crew={"role": "qa"})
        fixture.roster(self.root, {"qa": "Bad_QA"})
        self.refused(".claude/crew.json: /roles/qa: ")
        (self.root / ".claude/crew.json").unlink()
        fixture.members(self.root, {"roles": {"qa": {"title": "QA", "default": "Bad_QA"}}})
        self.refused("members.json: /roles/qa/default: ")

    def test_a_role_is_validated_and_named_in_the_problem(self):
        for role, info, field in (("qa", {"title": "", "default": "qa"}, "/roles/qa/title"),
                                  ("qa", {"title": 5, "default": "qa"}, "/roles/qa/title"),
                                  ("qa", {"default": "qa"}, "/roles/qa/title"),
                                  ("QA", {"title": "QA", "default": "qa"}, "/roles/QA/name")):
            with self.subTest(info=info):
                fixture.members(self.root, {"roles": {role: info}})
                self.refused("members.json: %s: " % field)
        fixture.members(self.root)
        fixture.manifest(self.root, "qa", description=7)
        self.refused("plugins/qa/plugin.json: /description: ")

    def test_the_crew_record_is_validated(self):
        checked = []
        real = registry.validate
        self.addCleanup(setattr, registry, "validate", real)
        registry.validate = lambda kind, record: (checked.append((kind, record["name"])), real(kind, record))
        seed.collect(self.root)
        self.assertIn(("crew", "default"), checked)

    def test_json_nested_too_deep_is_refused_not_crashed_on(self):
        fixture.write(self.root / "plugins/qa/plugin.json", "[" * 200000)
        self.refused("plugins/qa/plugin.json: is not valid JSON")

    def test_a_skill_folder_without_its_skill_file_is_refused_but_a_stale_cache_is_not(self):
        fixture.write(self.root / "plugins/qa/skills/gone/scripts/__pycache__/x.pyc", "")
        self.assertNotIn("gone", seed.collect(self.root)["skill"])
        fixture.write(self.root / "plugins/qa/skills/gone/scripts/x.py", "")
        self.refused("plugins/qa/skills/gone/SKILL.md")

    def test_a_name_used_twice_is_refused_naming_both_files(self):
        fixture.skill(self.root, "qa", "building")
        self.refused("plugins/developer/skills/building/SKILL.md", "plugins/qa/skills/building/SKILL.md", "/name")

    def test_a_shared_skill_that_does_not_exist_is_refused(self):
        fixture.manifest(self.root, "qa", shared_skills=["tickets", "nowhere"])
        self.refused("plugins/qa/plugin.json", "/shared_skills/1", "nowhere")

    def test_wrongly_shaped_sources_are_refused_not_crashed_on(self):
        for shared in ("tickets", [5], {"a": 1}):
            with self.subTest(shared=shared):
                fixture.manifest(self.root, "qa", shared_skills=shared)
                self.refused("plugins/qa/plugin.json", "/shared_skills")
        fixture.manifest(self.root, "qa")
        for data in ([], {}, {"roles": []}, {"roles": {"qa": 5}}, {"roles": {"qa": {"title": "QA", "default": "no"}}}):
            with self.subTest(members=data):
                fixture.members(self.root, data)
                self.refused("members.json", "/")


class ThisRepoTests(unittest.TestCase):
    def test_this_repo_loads_whole(self):
        found = seed.collect(ROOT)
        for kind, records in found.items():
            for record in records.values():
                registry.validate(kind, record)
        files = [p for p in ROOT.glob("plugins/*/skills/*/SKILL.md") if p.parts[-4] != "_template"]
        agents = [p for p in ROOT.glob("plugins/*/agents/*.md") if p.parts[-3] != "_template"]
        self.assertEqual(sorted(found["skill"]), sorted(p.parent.name for p in files))
        self.assertEqual(sorted(found["agent"]), sorted(p.stem for p in agents))
        self.assertIn("ticket-management", found["role"]["developer"]["skills"])
        self.assertEqual(found["member"]["typescript-developer"]["specialty"], "typescript")
        self.assertIn("typescript-development", found["member"]["typescript-developer"]["skills"])
        self.assertNotIn("typescript-development", found["member"]["developer"]["skills"])

    def test_its_crews_are_the_ones_the_crew_plugin_switches_between(self):
        sys.path.insert(0, str(ROOT / "plugins/_shared/skills/crew-workflow/scripts"))
        import roster
        members, crews = roster.load_members(), roster.load_crews()
        found = seed.collect(ROOT)["crew"]
        self.assertEqual(sorted(found), ["default", "typescript"])
        self.assertEqual(sorted(crews), sorted(found))
        if not (ROOT / ".claude" / "crew.json").exists():
            for name, crew in found.items():
                expected = [(role, member) for role, names in roster.effective(members, crews[name]).items() for member in names]
                self.assertEqual(sorted((entry["role"], entry["member"]) for entry in crew["roles"]), sorted(expected))

    def test_the_reader_agrees_with_the_repos_own_frontmatter_reader(self):
        for path in list(ROOT.glob("plugins/*/skills/*/SKILL.md")) + list(ROOT.glob("plugins/*/agents/*.md")):
            with self.subTest(path=path.name):
                text = path.read_text(encoding="utf-8")
                expected, _ = frontmatter.parse(text)
                got = seed.frontmatter(text)
                for field in ("name", "description", "license", "model"):
                    self.assertEqual(got.get(field), expected.get(field), field)
                self.assertEqual((got.get("metadata") or {}).get("version"),
                                 (expected.get("metadata") or {}).get("version"))


class CommandTests(unittest.TestCase):
    def run_in(self, folder, **more):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_")}
        env.update(XDG_CONFIG_HOME=str(self.tmp / "config"), XDG_DATA_HOME=str(self.tmp / "data"), **more)
        return subprocess.run([sys.executable, str(SCRIPTS / "seed.py")], cwd=str(folder), env=env,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.tmp), True)

    def test_outside_the_plugins_repo_it_stops_and_says_so(self):
        done = self.run_in(self.tmp, AI_AGENCY_PG_URI="postgresql://u:p4ss@127.0.0.1:1/x")
        self.assertEqual(done.returncode, 1)
        self.assertIn("not inside the ai_agency_plugins repository", done.stdout)
        self.assertIn("Nothing was written", done.stdout)

    def test_a_folder_inside_the_repo_is_enough_and_no_connection_is_explained(self):
        root = fixture.make(self.tmp / "repo")
        done = self.run_in(root / "plugins" / "qa")
        self.assertEqual(done.returncode, 1)
        self.assertIn("/postgres:setup", done.stdout)
        self.assertNotIn("Traceback", done.stderr)

    def test_an_invalid_source_is_reported_before_any_connection(self):
        root = fixture.make(self.tmp / "repo")
        fixture.write(root / "plugins/qa/skills/testing/SKILL.md", "---\nname: testing\n---\n")
        done = self.run_in(root, AI_AGENCY_PG_URI="postgresql://u:p4ss@127.0.0.1:1/x")
        self.assertEqual(done.returncode, 1)
        self.assertIn("plugins/qa/skills/testing/SKILL.md: /description: required", done.stdout)
        self.assertIn("Nothing was written", done.stdout)
        self.assertNotIn("p4ss", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
