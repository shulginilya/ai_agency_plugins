#!/usr/bin/env python3
"""Export and import files, without a database: their shape, their checks and what is kept out of them (#257)."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = PLUGIN.parent / "_shared" / "skills" / "registry" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import registry  # noqa: E402
import transfer  # noqa: E402
import jsonschema_lite  # noqa: E402

SECRET = "s3cr3t-pa55"
GOOD = {
    "format_version": 2, "type": "crew", "name": "default",
    "skills": [{"name": "building", "description": "Builds."}, {"name": "tickets", "description": "Files."}],
    "agents": [{"name": "implementer", "description": "Builds one slice.", "tools": ["Read"]}],
    "roles": [{"name": "developer", "title": "Developer", "skills": ["building", "tickets"], "agents": ["implementer"]}],
    "members": [{"name": "ada", "role": "developer", "specialty": "general", "skills": ["building"]}],
    "crews": [{"name": "default", "roles": [{"role": "developer", "member": "ada"}]}],
}
# as the version before members wrote it
OLDER = dict({key: value for key, value in GOOD.items() if key != "members"}, format_version=1)
EMPTY = {kind: {} for kind in registry.KINDS}


def changed(*path, to):
    """GOOD with one value replaced; to=None removes it."""
    data = copy.deepcopy(GOOD)
    here = data
    for key in path[:-1]:
        here = here[key]
    if to is None:
        del here[path[-1]]
    else:
        here[path[-1]] = to
    return data


class FileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.file = self.root / "crew.json"

    def refused(self, content):
        raw = content if isinstance(content, bytes) else json.dumps(content).encode()
        self.file.write_bytes(raw)
        with self.assertRaises(transfer.Refused) as caught:
            transfer.read(self.file)
        return str(caught.exception)

    def test_a_good_file_is_read_into_records_by_kind_and_name(self):
        for prefix in (b"", b"\xef\xbb\xbf"):  # an editor may add a BOM
            self.file.write_bytes(prefix + json.dumps(GOOD).encode())
            kind, name, records = transfer.read(self.file)
            self.assertEqual((kind, name), ("crew", "default"))
            self.assertEqual({kind: sorted(records[kind]) for kind in records},
                             {"skill": ["building", "tickets"], "agent": ["implementer"], "role": ["developer"],
                              "member": ["ada"], "crew": ["default"]})

    def test_records_are_read_in_the_shape_the_registry_gives_them_back(self):
        data = changed("roles", 0, "skills", to=["tickets", "building"])
        data["agents"][0]["tools"] = []
        data["skills"].append({"name": "alone", "description": "Alone."})
        data["roles"].append({"name": "a-role", "title": "A", "skills": [], "agents": []})
        data["members"] += [{"name": "x", "role": "a-role", "specialty": "general", "skills": []},
                            {"name": "a", "role": "developer", "specialty": "typescript", "skills": ["tickets", "building"]}]
        data["crews"][0]["roles"] += [{"role": "developer", "member": "a"}, {"role": "a-role", "member": "x"}]
        data["crews"].append({"name": "empty", "roles": []})
        self.file.write_text(json.dumps(data), encoding="utf-8")
        records = transfer.read(self.file)[2]
        self.assertEqual(records["role"]["developer"]["skills"], ["building", "tickets"])
        self.assertEqual(records["role"]["a-role"], {"name": "a-role", "title": "A"})
        self.assertNotIn("tools", records["agent"]["implementer"])
        self.assertEqual([(entry["role"], entry["member"]) for entry in records["crew"]["default"]["roles"]],
                         [("a-role", "x"), ("developer", "a"), ("developer", "ada")])
        self.assertEqual(records["member"]["a"]["skills"], ["building", "tickets"])
        self.assertEqual(records["member"]["x"], {"name": "x", "role": "a-role", "specialty": "general"})
        self.assertEqual(records["crew"]["empty"], {"name": "empty", "roles": []})

    def test_an_unknown_format_version_is_named_before_anything_else(self):
        for version in (3, 0, "1", True, 1.5, [1], {}):
            with self.subTest(version=version):
                self.assertIn("/format_version", self.refused({"format_version": version, "new_shape": 1}))
                self.assertIn("this plugin reads versions 1 and 2", self.refused({"format_version": version}))
        self.assertIn("/format_version: required", self.refused(changed("format_version", to=None)))

    def test_a_file_from_before_members_is_read_and_its_members_come_from_their_roles(self):
        data = json.loads(json.dumps(OLDER))
        data["roles"][0]["description"] = "Builds."
        data["roles"].append({"name": "qa", "title": "QA"})
        data["crews"][0]["roles"] += [{"role": "qa", "member": "zoe"}]
        # one that fills two roles on two crews: the role named like it counts, as in the migration
        data["crews"].append({"name": "other", "roles": [{"role": "developer", "member": "qa"}, {"role": "qa", "member": "qa"}]})
        self.file.write_text(json.dumps(data), encoding="utf-8")
        records = transfer.read(self.file)[2]
        self.assertEqual(records["member"], {})
        ada = {"name": "ada", "role": "developer", "specialty": "general", "description": "Builds.",
               "skills": ["building", "tickets"], "agents": ["implementer"]}
        found = transfer.with_members(records, EMPTY)["member"]
        self.assertEqual(found, {"ada": ada, "zoe": {"name": "zoe", "role": "qa", "specialty": "general"},
                                 "qa": {"name": "qa", "role": "qa", "specialty": "general"}})
        for record in found.values():
            registry.validate("member", record)
        # what the registry knows of a member is better than a guess
        known = dict(EMPTY, member={"ada": dict(ada, specialty="typescript")})
        self.assertEqual(sorted(transfer.with_members(records, known)["member"]), ["qa", "zoe"])
        self.assertIn("/crews/0/roles/0/role: no role", self.refused(dict(OLDER, roles=[])))

    def test_a_file_from_before_members_cannot_hold_any(self):
        for data in (dict(OLDER, members=[]), dict(OLDER, type="member", name="ada")):
            self.assertIn("version 1 has no members", self.refused(data))

    def test_a_file_that_is_not_an_export_is_refused(self):
        for raw in (b"", b"{", b"\xff\xfe{}", b"[" * 200000, b"[]", b"1", b"null"):
            with self.subTest(raw=raw[:5]):
                self.assertTrue(self.refused(raw))
        with self.assertRaises(transfer.Refused):
            transfer.read(self.root / "missing.json")
        with self.assertRaises(transfer.Refused):
            transfer.read(self.root)

    def test_each_problem_is_named_at_its_place(self):
        twice = copy.deepcopy(GOOD)
        twice["skills"].append({"name": "building", "description": "Again."})
        for data, problem in (
                (changed("skills", to=None), "/skills: required"),
                (changed("type", to="plugin"), "/type: not one of"),
                (changed("extra", to=1), "/extra: not allowed"),
                (changed("skills", to={}), "/skills: expected an array"),
                (changed("skills", 1, to="x"), "/skills/1: expected an object"),
                (changed("skills", 1, "description", to=None), "/skills/1/description: required"),
                (changed("roles", 0, "title", to=7), "/roles/0/title: expected a string"),
                (changed("agents", 0, "description", to="a\x00"), "/agents/0/description: holds a NUL"),
                (changed("crews", 0, "roles", 0, "member", to="A B"), "/crews/0/roles/0/member: does not match"),
                (changed("roles", 0, "skills", to=["building", "building"]), "/roles/0/skills/1: duplicate"),
                (twice, "/skills/2/name: duplicate"),
                (changed("roles", 0, "skills", 1, to="nope"), "/roles/0/skills/1: no skill nope in this file"),
                (changed("agents", to=[]), "/roles/0/agents/0: no agent implementer in this file"),
                (changed("roles", to=[]), "/crews/0/roles/0/role: no role developer in this file"),
                (changed("roles", to=[]), "/members/0/role: no role developer in this file"),
                (changed("members", to=[]), "/crews/0/roles/0/member: no member ada in this file"),
                (changed("members", to=None), "/members: required"),
                (changed("members", 0, "skills", 0, to="nope"), "/members/0/skills/0: no skill nope in this file"),
                (changed("name", to="other"), "/name: no crew other in this file")):
            with self.subTest(problem=problem):
                self.assertIn(problem, self.refused(data))

    def test_every_problem_is_named_not_only_the_first(self):
        data = changed("skills", 1, "description", to=None)
        data["roles"][0]["title"] = ""
        text = self.refused(data)
        self.assertIn("/skills/1/description", text)
        self.assertIn("/roles/0/title", text)

    def test_a_long_list_of_problems_is_cut_and_the_rest_counted(self):
        data = changed("skills", to=[{"name": "a%d" % at} for at in range(25)])
        lines = self.refused(data).splitlines()
        self.assertEqual((len(lines), lines[-1].strip()), (22, "... and 5 more"))

    def test_a_file_cannot_flood_the_output(self):
        self.assertLess(len(self.refused(changed("x" * 100000, to=1))), 1000)
        self.assertIn("more than 1000 records", self.refused(changed("skills", to=[{}] * 1001)))
        self.assertNotIn("records", self.refused(dict(GOOD, skills=[{}] * 1000, agents=[], roles=[], members=[], crews=[])))
        self.file.write_bytes(b" " * (transfer.MAX_BYTES + 1))
        with self.assertRaisesRegex(transfer.Refused, "too large"):
            transfer.read(self.file)

    def test_a_skip_is_quoted_without_its_control_characters(self):
        with self.assertRaises(transfer.Refused) as caught:
            transfer._skips(["a\x1b[31m"], {})
        self.assertNotIn("\x1b", str(caught.exception))

    def test_text_from_the_file_cannot_write_lines_or_colors_of_its_own(self):
        text = self.refused(changed("skills", 0, "x\n\x1b[31mImported: all\u202e", to=1))
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\u202e", text)
        self.assertFalse([line for line in text.splitlines() if line.strip().startswith("Imported")
                          or line.startswith("\x1b")], text)

    def test_the_script_names_the_problem_and_shows_no_traceback(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_")}
        env.update(HOME=str(self.root), USERPROFILE=str(self.root), XDG_CONFIG_HOME=str(self.root / "c"),
                   XDG_DATA_HOME=str(self.root / "d"), PYTHONIOENCODING="ascii")
        self.file.write_text(json.dumps(changed("skills", 0, "\u00e9", to=1)), encoding="utf-8")
        for args, expected in ((("import", str(self.file)), "not allowed"),
                               (("import", str(self.root / "none.json")), "none.json"),
                               (("export", "plugin", "x"), "no such type"),
                               (("export",), "name the type"), (("export", "crew"), "name the crew")):
            with self.subTest(args=args):
                done = subprocess.run([sys.executable, str(SCRIPTS / "transfer.py"), *args], capture_output=True,
                                      text=True, env=env, cwd=str(self.root), timeout=60, stdin=subprocess.DEVNULL)
                self.assertEqual((done.returncode, done.stderr), (1, ""), done.stdout)
                self.assertTrue(done.stdout.startswith("Not done: "), done.stdout)
                self.assertIn(expected, done.stdout)

    def test_the_readme_example_is_a_file_that_imports(self):
        readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
        block = next(part for part in readme.split("```json\n")[1:] if '"format_version"' in part)
        self.file.write_text(block.split("```")[0], encoding="utf-8")
        self.assertEqual(transfer.read(self.file)[:2], ("skill", "shipping"))

    def test_the_schema_describes_the_file(self):
        schema = jsonschema_lite.load(registry.SCHEMAS / "export.json")
        self.assertEqual(jsonschema_lite.errors(schema, GOOD), [])
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")


class SecretTests(unittest.TestCase):
    def found(self, text, uri=None, field="description"):
        records = {"skill": {"a": {"name": "a", field: text}}, "agent": {}, "role": {}, "member": {}, "crew": {}}
        return transfer.secrets_in(records, uri)

    def test_a_secret_is_found_and_its_place_named(self):
        for text in ("see postgresql://u:%s@h/db" % SECRET, "POSTGRES://ep-x.neon.tech/db",
                     "https://me:%s@example.com/x" % SECRET, "host=h password=%s" % SECRET,
                     "npg_" + "a1B2c3D4e5F6", "ghp_" + "a1" * 18, "github_pat_" + "a1" * 20, "sk-ant-" + "a1" * 20,
                     "AKIA" + "ABCD1234" * 2, "xoxb-" + "1234567890-abcdef", "AIza" + "a1" * 18,
                     "-----BEGIN " + "RSA PRIVATE KEY-----", "-----BEGIN " + "PRIVATE KEY-----",
                     "-----BEGIN " + "OPENSSH PRIVATE KEY-----", "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----",
                     "gho_" + "a1" * 18, "xoxp-" + "1234567890-abcdef", "xapp-" + "1-A1B2C3D4E5", "ASIA" + "ABCD1234" * 2,
                     "glpat-" + "a1" * 10, "sk_live_" + "a1" * 12, "npm_" + "a1" * 18, "hf_" + "a1" * 17,
                     "napi_" + "a1" * 20, "https://hooks.slack.com/services/" + "T0/B0/x1",
                     "redis://:%s@h" % SECRET, "mysql://u:ab/%s@h/db" % SECRET, "postgresql://[::1]/db",
                     "postgresql://%2Frun/db", "PASSWORD = " + SECRET, "PGPASSWORD=" + SECRET, "DB_PASSWORD=" + SECRET,
                     "passwd=" + SECRET, "pwd: " + SECRET, "password: " + SECRET, '"password": "%s"' % SECRET,
                     "API_KEY=" + "a1" * 8, "aws_secret_access_key = " + "a1" * 20, "client_secret=" + SECRET,
                     "PASSWORD=hunterhunter", "password = hunterhunter", "passwd=hunterhunter", "pwd=hunterhunter",
                     "password=$" + SECRET, "password=$ecret", "password=$A." + SECRET, "password=$K9;" + SECRET,
                     "password=$K9&" + SECRET, "password='$K9'" + SECRET, "password=$X)" + SECRET, "password=$X`" + SECRET,
                     "secret: $K9;" + SECRET, "http://me:12?%s@h/x" % SECRET,
                     "http://me:12?%s@h/x?a=b" % SECRET,
                     "password=$ECRETs", "token: $" + "a1" * 8,
                     "ghs_" + "a1" * 18, "xoxa-" + "1234567890-abcdef", "rk_test_" + "a1" * 12, "apikey=" + "a1" * 8,
                     "accessKey=" + "a1" * 8, "bearer " + "a1" * 10, "http://me:80%s@h/x" % SECRET,
                     "token='%s'" % SECRET, "Authorization: Bearer " + "a1" * 10, "eyJ" + "a1" * 10 + ".eyJ" + "b2" * 10 + ".c"):
            with self.subTest(text=text[:12]):
                problems = self.found("Before. %s after" % text)
                self.assertEqual(len(problems), 1, problems)
                self.assertTrue(problems[0].startswith("skill a: /description: "), problems)
                self.assertNotIn(text, problems[0])
                self.assertNotIn(SECRET, problems[0])

    def test_every_secret_in_a_record_is_named(self):
        records = {"skill": {"a": {"name": "a", "description": "password=x", "license": "password=y"}}, "agent": {},
                   "role": {}, "member": {}, "crew": {}}
        self.assertEqual([problem.split(": ")[1] for problem in transfer.secrets_in(records, None)],
                         ["/description", "/license"])

    def test_a_secret_in_a_list_is_found(self):
        records = {"skill": {}, "agent": {"a": {"name": "a", "tools": ["Read", "npg_" + "a1B2c3D4e5F6"]}},
                   "role": {}, "member": {}, "crew": {}}
        self.assertTrue(transfer.secrets_in(records, None)[0].startswith("agent a: /tools/1: "))

    def test_this_databases_own_password_is_found_as_written_and_decoded(self):
        uri = "postgresql://me:p%40ss-w0rd9@h/db"
        for text in ("it is p@ss-w0rd9.", "it is p%40ss-w0rd9."):
            self.assertEqual(len(self.found(text, uri)), 1, text)
        self.assertEqual(len(self.found("it is p@ss-w0rd9.", "postgresql:///db?host=h&password=p%40ss-w0rd9")), 1)

    def test_a_password_that_is_an_ordinary_word_is_not_looked_for_but_a_passphrase_is(self):
        for word, found in (("throwaway", 0), ("ab1", 0), ("Throwaway", 1), ("throwaway1", 1), ("correcthorsebattery", 1)):
            with self.subTest(word=word):
                self.assertEqual(len(self.found("It is %s." % word, "postgresql://u:%s@h/db" % word)), found)

    def test_ordinary_text_is_not_taken_for_a_secret(self):
        for text in ("Connects with a connection string (postgresql://...).", "Asks for a password.",
                     "Reviews the task-management-and-planning-of-everything skill.", "See https://example.com/a:b@c",
                     "Uses postgres.", "Secret: never print one. Token: ask for it.", "Runs http://localhost:8080/@scope/x.",
                     "Reads the API key from the environment.", "Bearer tokens are refused.", "Token: required-by-default.",
                     "Bearer authentication-required", "Run PGPASSWORD=$PGPASSWORD psql.", "password=${DB_PASSWORD}",
                     'export PGPASSWORD="$DB_PASSWORD"', "API_KEY=$MY_API_KEY_2", "Set token: ${TOKEN_2}.",
                     "(password=$ABC).", "PGPASSWORD='$ABC' psql", "[password=$ABC]", "password=$ABC& wait", "password=$ABC, then run.",
                     "password=$ABC: set it.", "password=$ABC!", "password=$ABC?", "Runs `PGPASSWORD=$ABC`; then stops.", '{"password": "$DB_PASS_1"}',
                     "Opens http://localhost:3000?u=me@x.com."):
            with self.subTest(text=text):
                self.assertEqual(self.found(text, "postgresql://postgres:postgres@h/db"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
