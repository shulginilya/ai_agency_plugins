#!/usr/bin/env python3
"""Commands several plugins share: plugins/_shared/commands, listed in "shared_commands"."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _helpers import ROOT

from tools.apkit.build import build
from tools.apkit.model import SourceError, load_plugin
from tools.apkit.targets import load_targets

sys.path.insert(0, str(ROOT / "integrations" / "crew"))
import lifecycle_diagram  # noqa: E402
import members  # noqa: E402
import skills_diagram  # noqa: E402

SHARED = ("address-review", "bisect", "resolve-conflicts", "ship", "start", "tdd", "verify")
DEVELOPERS = ("developer", "typescript-developer")
SKILL = "---\nname: %s\ndescription: Does it. Use when asked.\n---\n\nBody.\n"
COMMAND = "---\ndescription: Runs it.\nmodel: claude-opus-5-5\n---\n\n%s {{ARGS}}\n"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class FixtureTest(unittest.TestCase):
    """One plugin, `demo`, with its own command and skill, beside a shared command and skill."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.plugins = Path(self._tmp.name) / "plugins"
        write(self.plugins / "_shared" / "skills" / "common" / "SKILL.md", SKILL % "common")
        write(self.plugins / "_shared" / "skills" / "common" / "scripts" / "go.py", "print('go')\n")
        self.shared("check", "Follow the `common` skill: `python {{PLUGIN_ROOT}}/skills/common/scripts/go.py`.")
        write(self.plugins / "demo" / "skills" / "own" / "SKILL.md", SKILL % "own")
        write(self.plugins / "demo" / "commands" / "mine.md", COMMAND % "Follow the `own` skill.")

    def shared(self, name: str, text: str) -> None:
        write(self.plugins / "_shared" / "commands" / (name + ".md"), COMMAND % text)

    def load(self, **manifest):
        manifest = {"name": "demo", "version": "1.0.0", "description": "Demo.", "license": "MIT", **manifest}
        write(self.plugins / "demo" / "plugin.json", json.dumps(manifest))
        return load_plugin(self.plugins / "demo")

    def refused(self, *parts, **manifest):
        with self.assertRaises(SourceError) as caught:
            self.load(**manifest)
        for part in parts:
            self.assertIn(part, str(caught.exception).replace(os.sep, "/"))


def broken_paths(root: Path) -> list:
    """The script paths in a build's commands, agents and skills that are no file on this machine."""
    out = []
    for doc in (p for p in root.rglob("*") if p.suffix in (".md", ".toml") and p.name != "INSTALL.md"):
        for path in re.findall(r"""(?:python |["`])((?:[A-Za-z]:)?[\\/][^"`\s]*?\.py)(?=["`\s]|$)""", doc.read_text(encoding="utf-8")):
            if not Path(path.replace("\\\\", "\\")).is_file():
                out.append((doc.relative_to(root).as_posix(), path))
    return out


class BrokenPathsTest(FixtureTest):
    def test_a_checkout_under_a_folder_with_py_in_its_name_is_fine(self):
        real = write(Path(self._tmp.name) / ".pyenv" / "go.py", "")
        gone = real.with_name("gone.py")
        out = Path(self._tmp.name) / "out"
        write(out / "a.md", 'Run `python %s`, then "%s" --x.\n' % (real, gone))
        self.assertEqual(broken_paths(out), [("a.md", str(gone))])


class LoadTest(FixtureTest):
    def test_a_listed_command_joins_the_plugins_own(self):
        plugin = self.load(shared_commands=["check"], shared_skills=["common"])
        self.assertEqual([c.name for c in plugin.commands], ["mine", "check"])

    def test_nothing_is_borrowed_unasked(self):
        self.assertEqual([c.name for c in self.load().commands], ["mine"])

    def test_the_list_must_be_names(self):
        for bad in ("check", [1], {"check": True}):
            with self.subTest(shared_commands=bad):
                self.refused("demo/plugin.json", "'shared_commands' must be a list of command names",
                             shared_commands=bad, shared_skills=["common"])

    def test_an_unknown_command_is_refused_by_name(self):
        self.refused("demo/plugin.json", "'nowhere'", "not found", shared_commands=["nowhere"])

    def test_a_name_may_not_leave_the_shared_folder(self):
        write(self.plugins / "_shared" / "secret.md", COMMAND % "x")
        self.refused("demo/plugin.json", "not found", shared_commands=["../secret"])

    def test_a_clash_with_the_plugins_own_command_is_refused(self):
        self.shared("mine", "Follow the `common` skill.")
        self.refused("demo/plugin.json", "'mine'", "clashes", shared_commands=["mine"], shared_skills=["common"])

    def test_a_command_listed_twice_is_refused(self):
        self.refused("demo/plugin.json", "'check'", "clashes",
                     shared_commands=["check", "check"], shared_skills=["common"])

    def test_a_command_whose_skill_the_plugin_lacks_is_refused(self):
        self.refused("demo/plugin.json", "'check'", "'common'", shared_commands=["check"])

    def test_a_skill_named_only_in_words_counts_too(self):
        self.shared("talk", "Follow the `common`\nskill.")
        self.refused("demo/plugin.json", "'talk'", "'common'", shared_commands=["talk"])

    def test_a_skill_named_only_by_its_path_counts_too(self):
        self.shared("run", "Run `python {{PLUGIN_ROOT}}/skills/common/scripts/go.py`.")
        self.refused("demo/plugin.json", "'run'", "'common'", shared_commands=["run"])

    def test_a_shared_skill_its_skill_sends_the_reader_to_is_needed_too(self):
        write(self.plugins / "_shared" / "skills" / "common" / "SKILL.md",
              SKILL % "common" + "\nThen use the `deeper` skill, not the `elsewhere` skill.\n")
        write(self.plugins / "_shared" / "skills" / "deeper" / "SKILL.md",
              SKILL % "deeper" + "\nRun `python ../deepest/scripts/x.py`.\n")
        write(self.plugins / "_shared" / "skills" / "deepest" / "SKILL.md",
              SKILL % "deepest" + "\nBack to the `common` skill.\n")
        self.refused("'check'", "'deeper'", shared_commands=["check"], shared_skills=["common"])
        self.refused("'check'", "'deepest'", shared_commands=["check"], shared_skills=["common", "deeper"])
        self.load(shared_commands=["check"], shared_skills=["common", "deeper", "deepest"])

    def test_the_plugins_own_skill_satisfies_a_shared_command(self):
        self.shared("talk", "Follow the `own` skill.")
        self.assertIn("talk", [c.name for c in self.load(shared_commands=["talk"]).commands])


class MovedSkillTest(FixtureTest):
    """git keeps the ignored caches of a skill folder that moved away, so the old folder stays behind."""

    def test_a_folder_holding_only_caches_is_no_skill(self):
        write(self.plugins / "demo" / "skills" / "moved" / "scripts" / "__pycache__" / "go.cpython-310.pyc", "")
        self.assertEqual([s.name for s in self.load().skills], ["own"])

    def test_a_folder_with_real_files_and_no_skill_file_is_still_refused(self):
        write(self.plugins / "demo" / "skills" / "broken" / "scripts" / "go.py", "")
        self.refused("skills/broken", "missing SKILL.md")


class BuildTest(FixtureTest):
    def test_every_target_gets_the_command_with_paths_to_its_own_copy(self):
        plugin = self.load(shared_commands=["check"], shared_skills=["common"])
        dist = Path(self._tmp.name) / "dist"
        emitted = 0
        for target in load_targets(ROOT / "targets"):
            with self.subTest(target=target.id):
                result = build(plugin, target, dist)
                if not target.component("commands").emitted:
                    self.assertIn("commands", dict(result.skipped))
                    continue
                emitted += 1
                built = [p for p in result.root.rglob("check.*") if p.suffix in (".md", ".toml")]
                self.assertEqual(len(built), 1, list(result.root.rglob("*")))
                text = built[0].read_text(encoding="utf-8")
                self.assertNotIn("{{PLUGIN_ROOT}}", text)
                self.assertIn("skills/common/scripts/go.py", text)
                self.assertTrue(list(result.root.rglob("common/scripts/go.py")))
                if target.id != "claude-code":  # no bundle at run time: the path must work as it stands
                    self.assertRegex(text, r"python [^`]*common[\\/]+scripts[\\/]+go\.py")
                    self.assertEqual(broken_paths(result.root), [])
        self.assertGreaterEqual(emitted, 2)

    def test_the_source_only_key_does_not_reach_the_harness(self):
        plugin = self.load(shared_commands=["check"], shared_skills=["common"])
        result = build(plugin, load_targets(ROOT / "targets", ["claude-code"])[0], Path(self._tmp.name) / "dist")
        manifest = json.loads((result.root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertNotIn("shared_commands", manifest)


class CrewReadersTest(FixtureTest):
    """The crew's catalogue and diagrams count a shared command as the command of each plugin that lists it."""

    def setUp(self):
        super().setUp()
        self.shared("ship", "Follow the `common` skill, then `board.py move`.")
        self.load(shared_commands=["ship"], shared_skills=["common"], crew={"role": "demo"})

    def test_members_lists_it_as_a_step(self):
        team = write(Path(self._tmp.name) / "team.json", json.dumps({"crew": {"demo": {"role": "Demo"}}}))
        data, errors = members.build(self.plugins, team)
        self.assertEqual(errors, [])
        self.assertEqual(data["roles"]["demo"]["steps"], {"mine": "/demo:mine", "ship": "/demo:ship"})

    def test_the_lifecycle_diagram_sees_the_card_it_moves(self):
        write(self.plugins / "_template" / "commands" / "example.md", COMMAND % "Run `board.py move`.")
        self.assertEqual(lifecycle_diagram.command_moves(self.plugins, "In review"),
                         {("demo", "In review"): ["/demo:ship"]})

    def test_the_skills_diagram_gives_it_to_the_plugin_and_not_to_shared(self):
        before = len(skills_diagram.warnings)
        loaded = skills_diagram.load_plugins(self.plugins)
        skills_diagram.link(loaded)
        self.assertEqual([c["name"] for c in loaded["demo"]["commands"]], ["/demo:mine", "/demo:ship"])
        self.assertEqual(loaded["_shared"]["commands"], [])
        self.assertEqual(loaded["_shared"]["skills"]["common"]["used_by"], ["/demo:ship"])
        self.assertEqual(skills_diagram.warnings[before:], [])


class DevelopersTest(unittest.TestCase):
    """The five commands every developer plugin has, each from the one shared source."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.built, target = {}, load_targets(ROOT / "targets", ["claude-code"])[0]
        for name in DEVELOPERS:
            plugin = load_plugin(ROOT / "plugins" / name)
            # alone, so a path that only works beside another plugin or the source fails
            cls.built[name] = build(plugin, target, Path(cls._tmp.name) / name).root

    def test_each_developer_lists_the_five_and_keeps_no_copy(self):
        for name in DEVELOPERS:
            root = ROOT / "plugins" / name
            listed = json.loads((root / "plugin.json").read_text(encoding="utf-8")).get("shared_commands") or []
            self.assertLessEqual(set(SHARED), set(listed), name)
            for command in SHARED:
                self.assertFalse((root / "commands" / (command + ".md")).exists(), (name, command))

    def test_the_developer_keeps_its_eleven_commands(self):
        self.assertEqual(sorted(p.stem for p in (self.built["developer"] / "commands").glob("*.md")),
                         ["address-review", "bisect", "diagnose", "fix", "implement", "refactor", "resolve-conflicts",
                          "ship", "start", "tdd", "verify"])

    def test_every_script_a_command_names_is_built_and_starts(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        for name, root in self.built.items():
            scripts = set()
            for command in sorted((root / "commands").glob("*.md")):
                text = command.read_text(encoding="utf-8")
                scripts |= set(re.findall(r"(skills/[\w-]+/scripts/\w+\.py)", text))
            self.assertIn("skills/ship-change/scripts/ship_check.py", scripts)
            for script in sorted(scripts):
                with self.subTest(plugin=name, script=script):
                    done = subprocess.run([sys.executable, str(root / script), "--help"], env=env,
                                          capture_output=True, text=True, check=False)
                    self.assertEqual(done.returncode, 0, done.stderr)

    def test_every_path_works_on_the_targets_without_a_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            for target in load_targets(ROOT / "targets"):
                for name in DEVELOPERS:
                    with self.subTest(target=target.id, plugin=name):
                        if target.id != "claude-code":
                            root = build(load_plugin(ROOT / "plugins" / name), target, Path(tmp)).root
                            self.assertEqual(broken_paths(root), [])

    def test_bisect_checks_its_verdict_at_both_ends(self):
        for name, root in self.built.items():
            text = (root / "commands" / "bisect.md").read_text(encoding="utf-8")
            self.assertRegex(text, r'git_bisect\.py" --check --cmd', name)
            self.assertRegex(" ".join(text.split()), r"good ref[^.]*`--check`[^.]*exit 0", name)

    def test_every_sibling_skill_path_exists_in_each_build(self):
        for name, root in self.built.items():
            for skill in (root / "skills").glob("*/SKILL.md"):
                for path in re.findall(r"(\.\./[\w-]+/[\w./-]+\.(?:py|md))", skill.read_text(encoding="utf-8")):
                    with self.subTest(plugin=name, skill=skill.parent.name, path=path):
                        self.assertTrue((skill.parent / path).is_file())

    def test_shared_text_names_no_command_or_skill_only_one_developer_has(self):
        skills = {n: {p.name for p in (r / "skills").iterdir()} for n, r in self.built.items()}
        commands = {n: {p.stem for p in (r / "commands").glob("*.md")} for n, r in self.built.items()}
        texts = {p: p.read_text(encoding="utf-8") for p in (ROOT / "plugins/_shared/commands").glob("*.md")}
        listed = [set(json.loads((ROOT / "plugins" / n / "plugin.json").read_text(encoding="utf-8"))["shared_skills"])
                  for n in DEVELOPERS]
        for skill in sorted(set.intersection(*listed)):
            for p in (ROOT / "plugins/_shared/skills" / skill).rglob("*"):
                if p.suffix in (".md", ".py"):
                    texts[p] = p.read_text(encoding="utf-8")
        self.assertGreaterEqual(len(texts), 11)
        only = {n: skills[n] - skills[o] for n, o in (DEVELOPERS, DEVELOPERS[::-1])}
        for path, text in texts.items():
            with self.subTest(file=path.relative_to(ROOT).as_posix()):
                self.assertNotRegex(text, r"/(?:typescript-)?developer:")
                named = {n: {s for s in only[n] if re.search(r"\b%s\b" % s, text)} for n in DEVELOPERS}
                self.assertEqual(bool(named["developer"]), bool(named["typescript-developer"]), named)
                for command in re.findall(r"`/([a-z-]+)[ `]", text):
                    self.assertTrue(all(command in c for c in commands.values()), command)

    def test_the_hook_and_the_server_list_a_repositorys_checks_from_the_source_and_the_build(self):
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "verify_commands"}}
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            write(Path(tmp) / "package.json", json.dumps({"scripts": {"test": "vitest"}}))
            call["params"]["arguments"] = {"cwd": tmp}
            for root in (ROOT / "plugins" / "developer", self.built["developer"]):
                for script, sent in (("scripts/dev_context.py", {"cwd": tmp}), ("mcp/server.py", call)):
                    with self.subTest(root=root.as_posix(), script=script):
                        done = subprocess.run([sys.executable, str(root / script)], input=json.dumps(sent) + "\n",
                                              capture_output=True, text=True, check=False, cwd=tmp)
                        self.assertIn("npm run test", done.stdout, done.stderr)


    def test_the_server_reads_the_moved_regression_tools_from_the_source_and_the_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            # the source as it is after an update: git left the moved skill's caches behind
            plugins = Path(tmp) / "plugins"
            ignore = shutil.ignore_patterns("__pycache__")
            shutil.copytree(ROOT / "plugins" / "developer", plugins / "developer", ignore=ignore)
            shutil.copytree(ROOT / "plugins" / "_shared", plugins / "_shared", ignore=ignore)
            for skill in ("regression-triage", "repo-checks"):
                write(plugins / "developer" / "skills" / skill / "scripts" / "__pycache__" / "x.pyc", "")
            repo = Path(tmp) / "repo"
            write(repo / "a.txt", "a\n")
            write(repo / "package.json", json.dumps({"scripts": {"test": "vitest"}}))
            for args in (("init", "-q"), ("add", "."), ("-c", "user.email=t@example.com", "-c", "user.name=T",
                                                       "-c", "commit.gpgsign=false",
                                                       "commit", "-q", "-m", "first commit")):
                subprocess.run(["git", *args], cwd=repo, check=True)
            calls = (("bug_playbook", {"topic": "bisect"}, "bisect"),
                     ("change_history", {"cwd": str(repo), "path": "a.txt"}, "first commit"),
                     ("verify_commands", {"cwd": str(repo)}, "npm run test"))
            for root in (plugins / "developer", self.built["developer"]):
                sent = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                           "params": {"name": n, "arguments": a}}) + "\n"
                               for i, (n, a, _) in enumerate(calls))
                done = subprocess.run([sys.executable, str(root / "mcp" / "server.py")], input=sent,
                                      capture_output=True, text=True, check=False)
                for line, (name, _, said) in zip(done.stdout.splitlines() or [""], calls):
                    with self.subTest(root=root.name, tool=name):
                        result = json.loads(line or '{"result": {"isError": true}}')["result"]
                        self.assertFalse(result["isError"], line + done.stderr)
                        self.assertIn(said, result["content"][0]["text"])
                hook = subprocess.run([sys.executable, str(root / "scripts" / "dev_context.py")], text=True,
                                      input=json.dumps({"cwd": str(repo)}), capture_output=True, check=False)
                self.assertIn("npm run test", hook.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
