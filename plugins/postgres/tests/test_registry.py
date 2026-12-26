#!/usr/bin/env python3
"""The registry (#254): JSON Schemas for skills, agents, roles and crews, the records they accept and
refuse, and migrations that stay inside the registry schema. No database is needed here."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
ROOT = PLUGIN.parent.parent
SKILL = PLUGIN.parent / "_shared" / "skills" / "registry"
sys.path.insert(0, str(SKILL / "scripts"))
sys.path.insert(0, str(ROOT / "plugins" / "_shared" / "skills" / "postgres-layer" / "scripts"))
import pgmigrate  # noqa: E402
import registry  # noqa: E402

KINDS = ("skill", "agent", "role", "member", "crew")
VALID = {
    "skill": {"name": "pdf-tools", "description": "Reads and writes PDF files.", "license": "MIT",
              "version": "1.0.0"},
    "agent": {"name": "reviewer", "description": "Reviews one dimension of a change.", "model": "sonnet",
              "tools": ["Read", "Grep"]},
    "role": {"name": "developer", "title": "Developer", "description": "Builds the change.",
             "skills": ["pdf-tools"], "agents": ["reviewer"]},
    "member": {"name": "developer", "role": "developer", "specialty": "general", "description": "Builds it.",
               "skills": ["pdf-tools"], "agents": ["reviewer"]},
    "crew": {"name": "default", "description": "The agency's crew.",
             "roles": [{"role": "developer", "member": "developer"}]},
}
# per kind: a field given the wrong JSON type, and a required field left out
WRONG_TYPE = {"skill": ("description", 5), "agent": ("tools", "Read"), "role": ("skills", "pdf-tools"),
              "member": ("specialty", 5),
              "crew": ("roles", {"role": "developer"})}
REQUIRED = {"skill": "description", "agent": "description", "role": "title", "member": "role", "crew": "roles"}


class SchemaFileTests(unittest.TestCase):
    def test_each_schema_is_draft_2020_12_with_a_stable_id_of_its_own(self):
        ids = set()
        for kind in KINDS:
            schema = json.loads((SKILL / "schemas" / ("%s.json" % kind)).read_text(encoding="utf-8"))
            self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema", kind)
            self.assertTrue(schema["$id"].endswith("/registry/%s.json" % kind), schema["$id"])
            self.assertTrue(schema["$id"].startswith("https://"), schema["$id"])
            ids.add(schema["$id"])
        self.assertEqual(len(ids), len(KINDS))

    def test_the_kinds_are_exactly_the_five_resources(self):
        self.assertEqual(sorted(registry.KINDS), sorted(KINDS))


class ValidationTests(unittest.TestCase):
    def test_a_valid_record_of_each_kind_passes(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                registry.validate(kind, VALID[kind])

    def test_a_wrong_type_is_refused_naming_the_field(self):
        for kind in KINDS:
            field, value = WRONG_TYPE[kind]
            with self.subTest(kind=kind):
                with self.assertRaises(registry.Invalid) as caught:
                    registry.validate(kind, dict(VALID[kind], **{field: value}))
                self.assertIn("/%s" % field, str(caught.exception))

    def test_a_missing_field_is_refused_naming_it(self):
        for kind in KINDS:
            field = REQUIRED[kind]
            with self.subTest(kind=kind):
                record = {k: v for k, v in VALID[kind].items() if k != field}
                with self.assertRaises(registry.Invalid) as caught:
                    registry.validate(kind, record)
                self.assertIn(field, str(caught.exception))

    def test_a_name_with_a_trailing_newline_is_refused(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                with self.assertRaises(registry.Invalid) as caught:
                    registry.validate(kind, dict(VALID[kind], name=VALID[kind]["name"] + "\n"))
                self.assertIn("/name", str(caught.exception))

    def test_an_unknown_field_is_refused(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                with self.assertRaises(registry.Invalid) as caught:
                    registry.validate(kind, dict(VALID[kind], extra=1))
                self.assertIn("extra", str(caught.exception))

    def test_a_skill_name_follows_the_agent_skills_spec(self):
        for name in ("a", "pdf-tools", "a1-b2", "x" * 64):
            with self.subTest(name=name):
                registry.validate("skill", dict(VALID["skill"], name=name))
        for name in ("", "Pdf", "pdf_tools", "-a", "a-", "a--b", "x" * 65, "pdf tools"):
            with self.subTest(name=name):
                with self.assertRaises(registry.Invalid) as caught:
                    registry.validate("skill", dict(VALID["skill"], name=name))
                self.assertIn("/name", str(caught.exception))

    def test_a_skill_description_is_one_to_1024_characters(self):
        registry.validate("skill", dict(VALID["skill"], description="x" * 1024))
        for description in ("", "x" * 1025):
            with self.assertRaises(registry.Invalid) as caught:
                registry.validate("skill", dict(VALID["skill"], description=description))
            self.assertIn("/description", str(caught.exception))

    def test_a_crew_role_entry_names_its_role_and_member(self):
        with self.assertRaises(registry.Invalid) as caught:
            registry.validate("crew", dict(VALID["crew"], roles=[{"role": "developer"}]))
        self.assertIn("/roles/0/member", str(caught.exception))
        with self.assertRaises(registry.Invalid) as caught:
            registry.validate("crew", dict(VALID["crew"], roles=[{"role": "Dev", "member": "developer"}]))
        self.assertIn("/roles/0/role", str(caught.exception))

    def test_links_name_records_by_their_name_rule(self):
        with self.assertRaises(registry.Invalid) as caught:
            registry.validate("role", dict(VALID["role"], skills=["Bad Name"]))
        self.assertIn("/skills/0", str(caught.exception))

    def refused(self, kind, record, path):
        with self.assertRaises(registry.Invalid) as caught:
            registry.validate(kind, record)
        self.assertIn(path, str(caught.exception))

    def test_every_kind_is_an_object_with_a_name(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                self.refused(kind, [], "object")
                self.refused(kind, {k: v for k, v in VALID[kind].items() if k != "name"}, "name")

    def test_every_name_and_description_has_its_limits(self):
        for kind in KINDS:
            with self.subTest(kind=kind):
                registry.validate(kind, dict(VALID[kind], name="x" * 64))
                for name in ("", "x" * 65, "Bad", 5):
                    self.refused(kind, dict(VALID[kind], name=name), "/name")
                for description in ("", "x" * 1025, 5):
                    self.refused(kind, dict(VALID[kind], description=description), "/description")

    def test_every_free_text_field_has_its_type_and_limit(self):
        for kind, field, limit in (("skill", "license", 64), ("skill", "version", 64), ("agent", "model", 64),
                                   ("role", "title", 128)):
            with self.subTest(field=field):
                for value in (5, "", "x" * (limit + 1)):
                    self.refused(kind, dict(VALID[kind], **{field: value}), "/%s" % field)
        for value in ([5], [""], ["x" * 129]):
            self.refused("agent", dict(VALID["agent"], tools=value), "/tools/0")

    def test_a_member_names_its_role_and_specialty_by_the_name_rule(self):
        for field in ("role", "specialty"):
            self.refused("member", {k: v for k, v in VALID["member"].items() if k != field}, "/" + field)
            for value in ("", "Type Script", "x" * 65, 5):
                self.refused("member", dict(VALID["member"], **{field: value}), "/" + field)

    def test_every_link_list_holds_names(self):
        for kind, field in (("role", "skills"), ("role", "agents"), ("member", "skills"), ("member", "agents")):
            for value in (["Bad Name"], [5]):
                self.refused(kind, dict(VALID[kind], **{field: value}), "/%s/0" % field)

    def test_every_crew_role_entry_is_a_role_and_a_member_only(self):
        good = {"role": "developer", "member": "developer"}
        for entry in ("developer", dict(good, x=1), {"member": "developer"}, dict(good, member="Bad"),
                      dict(good, role="x" * 65), dict(good, member="x" * 65)):
            with self.subTest(entry=entry):
                self.refused("crew", dict(VALID["crew"], roles=[entry]), "/roles/0")

    def test_a_repeated_link_is_refused_as_the_table_would(self):
        one, other = {"role": "developer", "member": "a"}, {"member": "b", "role": "developer"}
        registry.validate("crew", dict(VALID["crew"], roles=[one, other]))  # a role may have several members
        self.refused("crew", dict(VALID["crew"], roles=[one, other, {"member": "a", "role": "developer"}]),
                     "/roles/2: duplicate")
        self.refused("member", dict(VALID["member"], skills=["pdf-tools", "pdf-tools"]), "/skills/1")
        self.refused("role", dict(VALID["role"], skills=["pdf-tools", "pdf-tools"]), "/skills/1")
        self.refused("role", dict(VALID["role"], agents=["reviewer", "reviewer"]), "/agents/1")

    def test_a_nul_character_is_refused_anywhere(self):
        self.refused("skill", dict(VALID["skill"], description="x\x00y"), "/description")
        self.refused("agent", dict(VALID["agent"], tools=["Read", "R\x00"]), "/tools/1")

    def test_a_lone_surrogate_is_refused_anywhere(self):
        # what a JSON record file holding "\ud800" decodes to: no UTF-8 database can store it
        lone = json.loads('"x\\ud800y"')
        self.refused("skill", dict(VALID["skill"], description=lone), "/description")
        self.refused("agent", dict(VALID["agent"], tools=["Read", lone]), "/tools/1")
        self.refused("skill", dict(VALID["skill"], description=json.loads('"\\udfff"')), "/description")
        registry.validate("skill", dict(VALID["skill"], description=json.loads('"\\ud83d\\ude00 ok"')))

    def test_the_command_line_refuses_json_nested_too_deep(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "record.json"
            path.write_text("[" * 200000, encoding="utf-8")
            done = subprocess.run([sys.executable, str(SKILL / "scripts" / "registry.py"), "check", "skill", str(path)],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertNotIn("Traceback", done.stderr)

    def test_the_command_line_reports_a_key_it_cannot_print(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "record.json"
            path.write_text('{"name": "a", "description": "x", "\\ud800": 1}', encoding="utf-8")
            done = subprocess.run([sys.executable, str(SKILL / "scripts" / "registry.py"), "check", "skill", str(path)],
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1)
        self.assertNotIn("Traceback", done.stderr)
        self.assertIn("is not a valid skill", done.stdout)
        self.assertIn("\\ud800: not allowed", done.stdout)

    def test_an_unknown_kind_is_an_error(self):
        with self.assertRaises(ValueError):
            registry.validate("team", {})

    def test_the_command_line_checks_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = Path(tmp) / "good.json", Path(tmp) / "bad.json"
            good.write_text(json.dumps(VALID["skill"]), encoding="utf-8")
            bad.write_text(json.dumps(dict(VALID["skill"], name="Bad")), encoding="utf-8")
            script = str(SKILL / "scripts" / "registry.py")
            ok = subprocess.run([sys.executable, script, "check", "skill", str(good)], capture_output=True,
                                text=True, timeout=60)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            refused = subprocess.run([sys.executable, script, "check", "skill", str(bad)], capture_output=True,
                                     text=True, timeout=60)
            self.assertEqual(refused.returncode, 1)
            broken = Path(tmp) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            for path in (broken, Path(tmp) / "missing.json"):
                done = subprocess.run([sys.executable, script, "check", "skill", str(path)], capture_output=True,
                                      text=True, timeout=60)
                self.assertEqual(done.returncode, 1, path.name)
            self.assertIn("/name", refused.stdout + refused.stderr)


class ScopeTests(unittest.TestCase):
    def files(self):
        return sorted((SKILL / "migrations").glob("*.sql"))

    def test_every_migration_stays_inside_the_registry_schema(self):
        self.assertTrue(self.files())
        for path in self.files():
            with self.subTest(path=path.name):
                self.assertEqual(pgmigrate.outside(path.read_text(encoding="utf-8"), "registry"), [])

    def test_a_statement_outside_the_schema_would_be_caught(self):
        for path in self.files():
            text = path.read_text(encoding="utf-8") + "\nCREATE TABLE public.x (id int);\n"
            self.assertTrue(pgmigrate.outside(text, "registry"), path.name)

    def test_the_migrations_are_numbered_files_the_runner_accepts(self):
        self.assertEqual([m[1] for m in pgmigrate.migrations(SKILL / "migrations")],
                         [p.name for p in self.files()])


if __name__ == "__main__":
    unittest.main(verbosity=2)
