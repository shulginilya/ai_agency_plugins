#!/usr/bin/env python3
"""Crew members: each plugin's "crew" declaration in plugin.json, compiled into members.json (#229)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _helpers  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
CREW = ROOT / "integrations" / "crew"
SCRIPT = CREW / "members.py"
MEMBERS = ROOT / "plugins" / "_shared" / "skills" / "crew-workflow" / "scripts" / "members.json"
sys.path.insert(0, str(CREW))
import members  # noqa: E402

ROLES = ["developer", "designer", "scrum-master", "qa", "devops", "code-reviewer"]


def _plugin(root: Path, name: str, crew=None, commands=()):
    d = root / name
    (d / "commands").mkdir(parents=True)
    manifest = {"name": name, "version": "0.1.0"}
    if crew is not None:
        manifest["crew"] = crew
    (d / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    for c in commands:
        (d / "commands" / (c + ".md")).write_text("---\ndescription: x\n---\n", encoding="utf-8")


class RepoMembersTest(unittest.TestCase):
    def test_members_json_is_up_to_date(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "--check"], capture_output=True, text=True,
                                check=False)
        self.assertEqual(result.returncode, 0, "run python integrations/crew/members.py:\n" + result.stderr)

    def test_every_role_has_its_default_member_and_team_json_agrees(self):
        data = json.loads(MEMBERS.read_text(encoding="utf-8"))
        self.assertEqual(list(data["roles"]), ROLES)
        for role in ROLES:
            self.assertEqual(data["roles"][role]["default"], role)
        team = json.loads((CREW / "team.json").read_text(encoding="utf-8"))
        self.assertEqual([k for k in team["crew"] if k != "crew"], ROLES)
        self.assertEqual(data["roles"]["code-reviewer"]["title"], team["crew"]["code-reviewer"]["role"])

    def test_default_steps_are_the_role_plugins_own_commands(self):
        data = json.loads(MEMBERS.read_text(encoding="utf-8"))
        self.assertEqual(data["roles"]["code-reviewer"]["steps"], {"review": "/code-reviewer:review"})
        self.assertEqual(data["roles"]["qa"]["steps"]["verify"], "/qa:verify")
        self.assertIn("implement", data["roles"]["developer"]["steps"])

    def test_typescript_code_reviewer_can_replace_the_code_reviewer(self):
        data = json.loads(MEMBERS.read_text(encoding="utf-8"))
        ts = data["plugins"]["typescript-code-reviewer"]
        self.assertEqual(ts["role"], "code-reviewer")
        self.assertEqual(ts["steps"], {"review": "/typescript-code-reviewer:review <PR> --post"})
        self.assertTrue(ts["moves_cards"])
        self.assertNotIn("crew", data["plugins"])  # the workflow itself is no role


    def test_the_typescript_developer_can_take_every_developer_step(self):
        data = json.loads(MEMBERS.read_text(encoding="utf-8"))
        ts, role = data["plugins"]["typescript-developer"], data["roles"]["developer"]
        self.assertEqual(role["specialists"], [], "every crew role has one member")
        self.assertEqual((ts["role"], ts["specialty"], ts["files"]), ("developer", "typescript", ["package.json"]))
        self.assertEqual(set(ts["steps"]), set(role["steps"]))
        self.assertEqual(role["whole_change"], ["address-review", "bisect", "resolve-conflicts", "ship", "start", "tdd", "verify"])
        self.assertEqual(data["roles"]["code-reviewer"]["specialists"], [])
        self.assertEqual(data["plugins"]["typescript-code-reviewer"]["specialty"], "typescript")


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _plugin(self.root, "reviewer", {"role": "reviewer"}, ["review", "explain"])

    def tearDown(self):
        self.tmp.cleanup()

    def _team(self, *names):
        path = self.root / "team.json"
        path.write_text(json.dumps({"crew": {n: {"role": n.title()} for n in names}}), encoding="utf-8")
        return path

    def test_a_replacement_maps_some_of_the_roles_steps(self):
        _plugin(self.root, "alt", {"role": "reviewer", "steps": {"review": "/alt:check"}, "moves_cards": False},
                ["check"])
        data, errors = members.build(self.root, self._team("crew", "reviewer"))
        self.assertEqual(errors, [])
        self.assertEqual(data["roles"]["reviewer"],
                         {"title": "Reviewer", "default": "reviewer", "specialists": [], "whole_change": [],
                          "steps": {"explain": "/reviewer:explain", "review": "/reviewer:review"}})
        self.assertEqual(data["plugins"]["alt"], {"role": "reviewer", "steps": {"review": "/alt:check"},
                                                  "moves_cards": False, "specialty": "general", "files": [],
                                                  "code": []})

    def test_bad_crews_are_named(self):
        data = json.loads(MEMBERS.read_text(encoding="utf-8"))
        self.assertEqual(members.crew_problems(data, json.loads(members.CREWS.read_text(encoding="utf-8"))), [])

        def crew(**roles):
            return {"default": {"description": "D.", "roles": {}}, "ts": {"description": "T.", "roles": roles}}

        fine = {"developer": "typescript-developer", "qa": "off", "code-reviewer": ["typescript-code-reviewer"]}
        self.assertEqual(members.crew_problems(data, crew(**fine)), [])
        for crews, why in (([], "expected an object"), ({"ts": {}}, "default among them"),
                           ({"default": {"description": "D.", "roles": {"qa": "off"}}}, "the default members"),
                           ({"default": {"roles": {}}}, "needs a description"), (dict(crew(), **{"T S": {}}), "short lowercase"),
                           (crew(cook="off"), "'cook' is no crew role"), (crew(qa="developer"), "can't fill qa"),
                           (crew(qa=[]), "no member can't fill qa"), (crew(qa=["off"]), "can't fill qa"),
                           (crew(qa=[5]), "can't fill qa"), (crew(qa=["qa", "qa"]), "qa takes one member")):
            with self.subTest(why=why):
                self.assertIn(why, "\n".join(members.crew_problems(data, crews)))

    def test_bad_declarations_are_named(self):
        _plugin(self.root, "a", {"role": "nobody"})
        _plugin(self.root, "b", {"role": "reviewer", "steps": {"deploy": "/b:deploy"}}, ["deploy"])
        _plugin(self.root, "c", {"role": "reviewer", "steps": {"review": "/c:missing"}})
        _plugin(self.root, "d", {"role": "reviewer", "steps": {}})
        _, errors = members.build(self.root, self._team("crew", "reviewer"))
        text = "\n".join(errors)
        self.assertIn("a: role 'nobody'", text)
        self.assertIn("b: step 'deploy'", text)
        self.assertIn("c: /c:missing", text)
        self.assertIn("d: a replacement needs at least one step", text)

    def test_bad_specialties_are_named(self):
        good = {"role": "reviewer", "steps": {"review": "/%s:review"}, "specialty": "ts", "files": ["package.json"]}

        def plugin(name, **changes):
            crew = dict(good, steps={"review": "/%s:review" % name}, **changes)
            _plugin(self.root, name, {k: v for k, v in crew.items() if v is not None}, ["review"])

        plugin("a")
        plugin("c", specialty="Type Script")
        plugin("d", specialty="go", files=None)
        plugin("e", specialty="rust", files=["../Cargo.toml"])
        plugin("g", specialty="zig", code=["zig"])
        _, errors = members.build(self.root, self._team("crew", "reviewer"))
        text = "\n".join(errors)
        self.assertNotIn("a: ", text)
        self.assertIn("c: specialty", text)
        self.assertIn("d: a specialist names the files", text)
        self.assertIn("e: files", text)
        self.assertIn("g: code", text)

    def test_no_plugin_joins_a_role_on_the_default_crew(self):
        _plugin(self.root, "ts", {"role": "reviewer", "steps": {"review": "/ts:review"}, "specialty": "ts",
                                  "files": ["package.json"], "on_default_crew": True}, ["review"])
        data, errors = members.build(self.root, self._team("crew", "reviewer"))
        self.assertIn("ts: every crew role has one member", "\n".join(errors))
        self.assertEqual(data["roles"]["reviewer"]["specialists"], [])

    def test_a_crew_gives_each_role_one_member(self):
        data = json.loads(MEMBERS.read_text(encoding="utf-8"))
        self.assertTrue(all(info["specialists"] == [] for info in data["roles"].values()))
        crews = {"default": {"description": "D.", "roles": {}},
                 "ts": {"description": "T.", "roles": {"code-reviewer": ["code-reviewer", "typescript-code-reviewer"]}}}
        self.assertIn("crew ts: code-reviewer takes one member", "\n".join(members.crew_problems(data, crews)))

    def test_team_json_must_list_exactly_the_default_members(self):
        _, errors = members.build(self.root, self._team("crew", "reviewer", "ghost"))
        self.assertTrue(any("ghost" in e for e in errors), errors)
        _plugin(self.root, "extra", {"role": "extra"}, ["go"])
        _, errors = members.build(self.root, self._team("crew", "reviewer"))
        self.assertTrue(any("extra" in e and "team.json" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main(verbosity=2)
