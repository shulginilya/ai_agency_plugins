#!/usr/bin/env python3
"""The registry's read script and MCP server without a database (#256): the protocol, and every way a read can
fail. What they read is tested in test_postgres.py."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SERVER = PLUGIN / "mcp" / "server.py"
SCRIPT = PLUGIN.parent / "_shared" / "skills" / "registry" / "scripts" / "registry.py"
sys.path.insert(0, str(SCRIPT.parent))
sys.path.insert(0, str(SERVER.parent))
import registry  # noqa: E402
import server  # noqa: E402

UNREACHABLE = "postgresql://someone:p4ssw0rd@127.0.0.1:1/x"


class Case(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(tmp), True)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_")}
        self.env.update(XDG_CONFIG_HOME=str(tmp / "config"), XDG_DATA_HOME=str(tmp / "data"))

    def talk(self, *messages, **env):
        """Every reply the server gives to the messages, in order; a str is sent as it is."""
        lines = [m if isinstance(m, str) else json.dumps(dict({"jsonrpc": "2.0"}, **m)) for m in messages]
        done = subprocess.run([sys.executable, str(SERVER)], input="\n".join(lines) + "\n", capture_output=True,
                              text=True, encoding="utf-8", env=dict(self.env, **env), timeout=60)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(done.returncode, 0, done.stderr)
        return [json.loads(line) for line in done.stdout.splitlines()]

    def call(self, name, arguments, **env):
        reply = self.talk({"id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}, **env)[0]
        self.assertIn("result", reply, reply)
        return reply["result"]["isError"], reply["result"]["content"][0]["text"]

    def script(self, *args, **env):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                              env=dict(self.env, **env), stdin=subprocess.DEVNULL, timeout=60)


class ProtocolTests(Case):
    def test_it_starts_lists_its_tools_and_stays_up(self):
        version = json.loads((PLUGIN / "plugin.json").read_text(encoding="utf-8"))["version"]
        replies = self.talk({"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                            {"method": "notifications/initialized"}, "not json", "[]",
                            {"id": 2, "method": "tools/list"}, {"id": 3, "method": "nope"}, {"id": 4, "method": "ping"})
        self.assertEqual([r.get("id") for r in replies], [1, None, None, 2, 3, 4])
        self.assertEqual(replies[0]["result"]["serverInfo"], {"name": "registry", "version": version})
        self.assertEqual(replies[1]["error"]["code"], -32700)
        self.assertEqual(replies[4]["error"]["code"], -32601)
        tools = {tool["name"]: tool for tool in replies[3]["result"]["tools"]}
        self.assertEqual(sorted(tools), ["file", "files", "get", "list", "releases", "search", "skill-file",
                                        "skill-files"])
        for tool in tools.values():
            self.assertTrue(tool["annotations"]["readOnlyHint"])
        for name in ("get", "list"):
            self.assertEqual(tools[name]["inputSchema"]["properties"]["type"]["enum"],
                             ["skill", "agent", "role", "member", "crew"])
        self.assertEqual(tools["get"]["inputSchema"]["required"], ["type", "name"])

    def test_the_manifest_starts_this_server(self):
        path = PLUGIN / "mcp" / "servers.json"
        self.assertTrue(path.is_file())
        servers = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
        self.assertEqual(list(servers), ["registry"])
        self.assertEqual(servers["registry"]["command"], "sh")
        self.assertEqual(servers["registry"]["args"], [
            "-c", 'exec "$(command -v python3 || command -v python)" "$@"', "sh", "{{PLUGIN_ROOT}}/mcp/server.py"])

    def test_an_unknown_tool_is_an_error(self):
        for name in ("delete", None, ["get"]):
            reply = self.talk({"id": 1, "method": "tools/call", "params": {"name": name}})[0]
            self.assertEqual(reply["error"]["code"], -32602)
        self.assertEqual(self.talk({"id": 1, "method": "tools/call", "params": []})[0]["error"]["code"], -32602)


class UnexpectedTests(unittest.TestCase):
    def test_an_unexpected_error_is_reported_by_its_type_only(self):
        def broken(_):
            raise RuntimeError("p4ssw0rd")
        with mock.patch.dict(server.HANDLERS, {"list": broken}):
            reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list"}})
        self.assertTrue(reply["result"]["isError"])
        self.assertIn("RuntimeError", reply["result"]["content"][0]["text"])
        self.assertNotIn("p4ssw0rd", json.dumps(reply))


class FailureTests(Case):
    def fails(self, args, *parts, **env):
        """The script and the tool both fail, with each part in the message and no password or traceback."""
        done = self.script(*args, **env)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stdout, "")
        is_error, text = self.call(args[0], dict(zip(("type", "name"), args[1:])), **env)
        self.assertTrue(is_error)
        for message in (done.stderr, text):
            for part in parts:
                self.assertIn(part, message)
            for leak in ("p4ssw0rd", "Traceback", "postgresql://"):
                self.assertNotIn(leak, message)

    def test_an_unknown_type_is_named_with_the_types_there_are(self):
        for args in (("list", "team"), ("get", "team", "x")):
            self.fails(args, "team", "skill, agent, role, member, crew", AI_AGENCY_PG_URI=UNREACHABLE)

    def test_no_connection_points_at_setup(self):
        self.fails(("list", "skill"), "/postgres:setup")

    def test_a_missing_driver_points_at_setup(self):
        broken = Path(self.env["XDG_DATA_HOME"]).parent / "broken"
        broken.mkdir()
        (broken / "psycopg.py").write_text("raise ImportError('none')\n", encoding="utf-8")
        self.fails(("list", "skill"), "driver is not installed", "/postgres:setup",
                   AI_AGENCY_PG_URI=UNREACHABLE, PYTHONPATH=str(broken))

    def test_the_script_names_a_missing_argument(self):
        self.fails(("list",), "type", AI_AGENCY_PG_URI=UNREACHABLE)
        self.fails(("get",), "type", AI_AGENCY_PG_URI=UNREACHABLE)
        self.fails(("get", "skill"), "name", AI_AGENCY_PG_URI=UNREACHABLE)

    def test_a_connection_string_that_cannot_be_used_is_reported(self):
        self.fails(("list", "skill"), "registry cannot be read", "percent-encoded", AI_AGENCY_PG_URI="postgresql://u:p4ssw0rd/x@h/d")
        done = self.script("list", "skill", AI_AGENCY_PG_URI="postgresql://u:p4ssw0rd/x@h/d")
        self.assertTrue(done.stderr.rstrip().endswith("."), done.stderr)  # seed.py adds a sentence after it

    def test_arguments_that_are_missing_or_not_text_are_refused(self):
        for arguments in ({}, {"type": 5}, {"type": ["skill"]}, {"type": None}, [], "skill"):
            with self.subTest(arguments=arguments):
                is_error, text = self.call("list", arguments, AI_AGENCY_PG_URI=UNREACHABLE)
                self.assertTrue(is_error)
                self.assertIn("type", text)
        for arguments in ({"type": "skill"}, {"type": "skill", "name": 5}, {"type": "skill", "name": ""}):
            with self.subTest(arguments=arguments):
                is_error, text = self.call("get", arguments, AI_AGENCY_PG_URI=UNREACHABLE)
                self.assertTrue(is_error)
                self.assertIn("name", text)

    def test_release_reads_refuse_a_bad_argument_before_connecting(self):
        # an unreachable database: a refusal that names the argument proves nothing was asked of it
        for tool, arguments, part in (
                ("files", {}, "plugin"), ("files", {"plugin": 5}, "plugin"), ("releases", {"plugin": ""}, "plugin"),
                ("files", {"plugin": "qa", "release": 0}, "release"), ("files", {"plugin": "qa", "release": "1"}, "release"),
                ("files", {"plugin": "qa", "release": True}, "release"), ("file", {"plugin": "qa"}, "path"),
                ("file", {"plugin": "qa", "path": ""}, "path"), ("search", {}, "phrase"), ("search", {"phrase": "  "}, "phrase"),
                ("search", {"phrase": "x", "plugin": 3}, "plugin"),
                ("search", {"phrase": "a\nb"}, "line break"),
                ("skill-files", {}, "name the skill"), ("skill-files", {"skill": "Pr Review"}, "name the skill"),
                ("skill-files", {"skill": "a--b"}, "name the skill"), ("skill-files", {"skill": 5}, "name the skill"),
                ("skill-files", {"skill": "pr-review", "plugin": 3}, "plugin"),
                ("skill-file", {"skill": "x" * 65}, "name the skill"),
                ("skill-file", {"skill": "pr-review", "path": "../x"}, "inside the skill's folder"),
                ("skill-file", {"skill": "pr-review", "path": "/etc/passwd"}, "inside the skill's folder"),
                ("skill-file", {"skill": "pr-review", "path": "a//b"}, "inside the skill's folder"),
                ("skill-file", {"skill": "pr-review", "path": "a\\b"}, "inside the skill's folder"),
                ("skill-file", {"skill": "pr-review", "path": "./SKILL.md"}, "inside the skill's folder"),
                ("skill-file", {"skill": "pr-review", "path": ""}, "inside the skill's folder"),
                ("skill-file", {"skill": "pr-review", "path": 7}, "inside the skill's folder")):
            with self.subTest(tool=tool, arguments=arguments):
                is_error, text = self.call(tool, arguments, AI_AGENCY_PG_URI=UNREACHABLE)
                self.assertTrue(is_error)
                self.assertIn(part, text)
                self.assertNotIn("cannot be read", text)

    def test_the_script_reads_releases_with_the_same_refusals(self):
        for args, part in ((("files",), "plugin"), (("file", "qa"), "path"), (("search",), "phrase"),
                           (("files", "qa", "--release", "x"), "release")):
            with self.subTest(args=args):
                done = self.script(*args, AI_AGENCY_PG_URI=UNREACHABLE)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)  # argparse: a usage error
                self.assertIn(part, done.stderr)
        done = self.script("files", "qa", "--release", "0", AI_AGENCY_PG_URI=UNREACHABLE)
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("release must be a release id", done.stderr)
        for args, part in ((("skill-files", "Bad"), "name the skill"),
                           (("skill-file", "pr-review", "../SKILL.md"), "inside the skill's folder")):
            with self.subTest(args=args):
                done = self.script(*args, AI_AGENCY_PG_URI=UNREACHABLE)
                self.assertEqual((done.returncode, done.stdout), (1, ""))
                self.assertIn(part, done.stderr)
        done = self.script("skill-files", AI_AGENCY_PG_URI=UNREACHABLE)
        self.assertEqual(done.returncode, 2)
        self.assertIn("skill", done.stderr)


class ContractTests(unittest.TestCase):
    def test_the_readme_documents_the_contract(self):
        text = (PLUGIN / "README.md").read_text(encoding="utf-8")
        for part in ("## Read it", '"api_version": 1', '"items"', '"item"', "registry.py list", "registry.py get"):
            self.assertIn(part, text)
        self.assertIn("the seed writes each role once", " ".join(text.split()))
        examples = [json.loads(block) for block in re.findall(r"```json\n(\{.*?)```", text, re.S)]
        examples = [example for example in examples if "api_version" in example]  # test_transfer.py has the file's
        self.assertEqual([sorted(example) for example in examples], [
            ["api_version", "items", "type"], ["agents", "api_version", "item", "members", "roles", "skills", "type"]])
        for record in examples[0]["items"]:
            registry.validate(examples[0]["type"], record)
        crew = examples[1]
        registry.validate("crew", crew["item"])
        for field, kind in (("roles", "role"), ("members", "member"), ("skills", "skill"), ("agents", "agent")):
            for record in crew[field]:
                registry.validate(kind, record)


if __name__ == "__main__":
    unittest.main(verbosity=2)
