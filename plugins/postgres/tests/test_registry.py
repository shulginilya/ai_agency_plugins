#!/usr/bin/env python3
"""The registry (#254): JSON Schemas for skills, agents, roles and crews, the records they accept and
refuse, and migrations that stay inside the registry schema. No database is needed here."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
ROOT = PLUGIN.parent.parent
SKILL = PLUGIN / "skills" / "registry"
sys.path.insert(0, str(SKILL / "scripts"))
sys.path.insert(0, str(ROOT / "plugins" / "_shared" / "skills" / "postgres-layer" / "scripts"))
import pgmigrate  # noqa: E402
import registry  # noqa: E402

KINDS = ("skill", "agent", "role", "crew")
VALID = {
    "skill": {"name": "pdf-tools", "description": "Reads and writes PDF files.", "license": "MIT",
              "version": "1.0.0"},
    "agent": {"name": "reviewer", "description": "Reviews one dimension of a change.", "model": "sonnet",
              "tools": ["Read", "Grep"]},
    "role": {"name": "developer", "title": "Developer", "description": "Builds the change.",
             "skills": ["pdf-tools"], "agents": ["reviewer"]},
    "crew": {"name": "default", "description": "The agency's crew.",
             "roles": [{"role": "developer", "member": "developer"}]},
}
# per kind: a field given the wrong JSON type, and a required field left out
WRONG_TYPE = {"skill": ("description", 5), "agent": ("tools", "Read"), "role": ("skills", "pdf-tools"),
              "crew": ("roles", {"role": "developer"})}
REQUIRED = {"skill": "description", "agent": "description", "role": "title", "crew": "roles"}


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

    def test_the_kinds_are_exactly_the_four_resources(self):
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

    def test_an_unknown_kind_is_an_error(self):
        with self.assertRaises(ValueError):
            registry.validate("team", {})

    def test_the_command_line_checks_a_file(self):
        import subprocess
        import tempfile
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
