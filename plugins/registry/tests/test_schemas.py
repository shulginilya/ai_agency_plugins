#!/usr/bin/env python3
"""Each resource has a JSON Schema, and a record is refused with the field path named (#245, AC5)."""

from __future__ import annotations

import json
import unittest

from helpers import SCHEMAS
import schemas

VALID = {
    "skill": {"plugin": "_shared", "name": "crew-workflow", "version": "0.7.0",
              "description": "Runs ticket work through the crew."},
    "agent": {"plugin": "developer", "name": "implementer", "description": "Implements one slice.",
              "model": "sonnet", "tools": ["Read", "Edit"]},
    "role": {"name": "developer", "title": "Developer",
             "skills": [{"plugin": "developer", "name": "feature-implementation"}],
             "agents": [{"plugin": "developer", "name": "implementer"}]},
    "crew": {"name": "default", "title": "Default crew",
             "roles": [{"role": "developer", "member": "developer"}]},
}
REQUIRED = {"skill": ["plugin", "name", "version", "description"], "agent": ["plugin", "name", "description"],
            "role": ["name", "title"], "crew": ["name", "title", "roles"]}


class SchemaFilesTests(unittest.TestCase):
    def test_one_schema_per_resource_each_a_json_schema_with_an_id(self):
        for kind in schemas.KINDS:
            data = json.loads((SCHEMAS / ("%s.json" % kind)).read_text(encoding="utf-8"))
            self.assertEqual(data["$schema"], "https://json-schema.org/draft/2020-12/schema", kind)
            self.assertTrue(data["$id"].endswith("/%s.json" % kind), kind)
            self.assertEqual(data["type"], "object", kind)
            self.assertIs(data["additionalProperties"], False, kind)

    def test_kinds(self):
        self.assertEqual(sorted(schemas.KINDS), ["agent", "crew", "role", "skill"])


class ValidationTests(unittest.TestCase):
    def test_a_valid_record_of_each_kind_passes(self):
        for kind, record in VALID.items():
            self.assertEqual(schemas.errors(kind, record), [], kind)

    def test_a_missing_required_field_is_named(self):
        for kind, fields in REQUIRED.items():
            for field in fields:
                record = dict(VALID[kind])
                del record[field]
                problems = schemas.errors(kind, record)
                self.assertTrue(any(p.startswith("/%s:" % field) and "required" in p for p in problems),
                                (kind, field, problems))

    def test_a_wrong_type_is_named_with_its_path(self):
        record = dict(VALID["skill"], version=3)
        self.assertEqual(schemas.errors("skill", record), ["/version: expected a string"])
        record = dict(VALID["agent"], tools=["Read", 4])
        self.assertEqual(schemas.errors("agent", record), ["/tools/1: expected a string"])
        record = dict(VALID["crew"], roles=[{"role": "developer"}])
        self.assertEqual(schemas.errors("crew", record), ["/roles/0/member: required"])

    def test_a_trailing_newline_is_refused_as_standard_json_schema_refuses_it(self):
        self.assertEqual(schemas.errors("skill", dict(VALID["skill"], version="0.7.0\n")),
                         ["/version: does not match %s" % schemas.load("skill")["properties"]["version"]["pattern"]])
        self.assertTrue(schemas.errors("crew", dict(VALID["crew"], roles=[{"role": "qa", "member": "qa\n"}])))

    def test_a_wrong_type_on_a_role_or_a_crew_is_named(self):
        self.assertEqual(schemas.errors("role", dict(VALID["role"], title=3)), ["/title: expected a string"])
        self.assertEqual(schemas.errors("role", dict(VALID["role"], skills="x")), ["/skills: expected an array"])
        self.assertEqual(schemas.errors("crew", dict(VALID["crew"], roles="x")), ["/roles: expected an array"])

    def test_an_unknown_field_is_refused(self):
        self.assertEqual(schemas.errors("role", dict(VALID["role"], colour="red")),
                         ["/colour: not allowed"])

    def test_a_skill_name_follows_the_agent_skills_spec(self):
        ok = "a" * 64
        self.assertEqual(schemas.errors("skill", dict(VALID["skill"], name=ok)), [])
        for bad in ("a" * 65, "Crew-Workflow", "crew_workflow", "-crew", "crew--workflow", "", "crew-workflow\n"):
            self.assertTrue(schemas.errors("skill", dict(VALID["skill"], name=bad)), bad)

    def test_a_description_over_1024_characters_is_refused(self):
        problems = schemas.errors("skill", dict(VALID["skill"], description="x" * 1025))
        self.assertEqual(problems, ["/description: longer than 1024 characters"])

    def test_a_record_that_is_not_an_object_is_refused(self):
        self.assertEqual(schemas.errors("crew", ["default"]), [": expected an object"])

    def test_an_unknown_kind_is_an_error(self):
        with self.assertRaises(KeyError):
            schemas.errors("team", {})

    def test_validate_raises_with_every_problem(self):
        with self.assertRaises(schemas.Invalid) as caught:
            schemas.validate("skill", {"plugin": "_shared"})
        self.assertIn("skill", str(caught.exception))
        self.assertIn("/name: required", str(caught.exception))
        self.assertIn("/version: required", str(caught.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
