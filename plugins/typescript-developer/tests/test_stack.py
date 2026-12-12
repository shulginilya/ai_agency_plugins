#!/usr/bin/env python3
"""Tests for stack.py: what a Node.js repo uses and how to check it."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
STACK = PLUGIN / "skills" / "typescript-development" / "scripts" / "stack.py"


def write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def manifest(root: Path, **fields) -> None:
    write(root, "package.json", json.dumps(fields))


def run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(STACK), "--dir", str(root), *args],
                          capture_output=True, text=True, check=False)


def facts(root: Path) -> dict:
    result = run(root, "--json")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


class StackTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()


class PackageManagerTest(StackTestCase):
    def test_npm_lockfile_versions_and_engines(self):
        manifest(self.root, name="app", engines={"node": ">=20"},
                 dependencies={"react": "^19.1.0"}, devDependencies={"typescript": "~5.8.2"})
        write(self.root, "package-lock.json", "{}")
        out = run(self.root)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("package manager: npm (package-lock.json)", out.stdout)
        self.assertIn("node: >=20 (engines.node)", out.stdout)
        self.assertIn("typescript: ~5.8.2", out.stdout)
        self.assertIn("react: ^19.1.0", out.stdout)

    def test_each_lockfile_names_its_manager(self):
        for lockfile, manager in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"),
                                  ("bun.lock", "bun"), ("bun.lockb", "bun")):
            with self.subTest(lockfile=lockfile), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                manifest(root, name="app")
                write(root, lockfile, "")
                data = facts(root)
                self.assertEqual(data["manager"], manager)
                self.assertEqual(data["lockfile"], lockfile)

    def test_package_manager_field_wins_over_lockfile(self):
        manifest(self.root, name="app", packageManager="pnpm@9.12.0")
        write(self.root, "package-lock.json", "{}")
        self.assertEqual(facts(self.root)["manager"], "pnpm")

    def test_lockfile_in_a_parent_workspace(self):
        write(self.root, ".git/HEAD", "ref: refs/heads/main\n")
        write(self.root, "pnpm-lock.yaml", "")
        manifest(self.root, name="root", private=True)
        app = self.root / "apps" / "web"
        manifest(app, name="web")
        data = facts(app)
        self.assertEqual(data["manager"], "pnpm")
        self.assertEqual(data["lockfile"], "../../pnpm-lock.yaml")

    def test_no_lockfile_falls_back_to_npm_and_says_so(self):
        manifest(self.root, name="app")
        data = facts(self.root)
        self.assertEqual(data["manager"], "npm")
        self.assertIsNone(data["lockfile"])
        self.assertTrue(any("no lockfile" in note for note in data["notes"]))


class NodeVersionTest(StackTestCase):
    def test_nvmrc_when_engines_is_missing(self):
        manifest(self.root, name="app")
        write(self.root, ".nvmrc", "22\n")
        self.assertEqual(facts(self.root)["node"], {"version": "22", "source": ".nvmrc"})

    def test_node_version_file(self):
        manifest(self.root, name="app")
        write(self.root, ".node-version", "v20.11.1\n")
        self.assertEqual(facts(self.root)["node"], {"version": "v20.11.1", "source": ".node-version"})

    def test_engines_wins_over_nvmrc(self):
        manifest(self.root, name="app", engines={"node": "^22"})
        write(self.root, ".nvmrc", "20\n")
        self.assertEqual(facts(self.root)["node"]["source"], "engines.node")

    def test_not_declared(self):
        manifest(self.root, name="app")
        self.assertEqual(facts(self.root)["node"], {"version": None, "source": None})
        self.assertIn("node: not declared", run(self.root).stdout)


class AreasTest(StackTestCase):
    def test_missing_areas_say_not_used(self):
        manifest(self.root, name="api")
        out = run(self.root).stdout
        self.assertIn("typescript: not used", out)
        self.assertIn("react: not used", out)

    def test_references_follow_the_areas(self):
        manifest(self.root, name="api", devDependencies={"typescript": "5.8.2"})
        self.assertEqual(facts(self.root)["references"], ["node.md", "typescript.md"])
        manifest(self.root, name="web", dependencies={"react": "19.1.0", "react-dom": "19.1.0"},
                 devDependencies={"typescript": "5.8.2"})
        self.assertEqual(facts(self.root)["references"], ["node.md", "typescript.md", "react.md"])
        manifest(self.root, name="js")
        self.assertEqual(facts(self.root)["references"], ["node.md"])


class ChecksTest(StackTestCase):
    def test_scripts_run_through_the_manager(self):
        manifest(self.root, name="app", devDependencies={"typescript": "5.8.2"},
                 scripts={"typecheck": "tsc --noEmit", "lint": "eslint .", "test": "vitest", "build": "vite build"})
        write(self.root, "pnpm-lock.yaml", "")
        (self.root / "node_modules").mkdir()
        checks = facts(self.root)["checks"]
        self.assertEqual(checks["typecheck"], "pnpm run typecheck")
        self.assertEqual(checks["lint"], "pnpm run lint")
        self.assertEqual(checks["test"], "CI=true pnpm run test")
        self.assertEqual(checks["build"], "pnpm run build")

    def test_type_check_script_name_is_found(self):
        manifest(self.root, name="app", devDependencies={"typescript": "5.8.2"},
                 scripts={"type-check": "tsc --noEmit"})
        self.assertEqual(facts(self.root)["checks"]["typecheck"], "npm run type-check")

    def test_typecheck_falls_back_to_local_tsc(self):
        for lockfile, expected in (("package-lock.json", "npx --no tsc --noEmit"),
                                   ("pnpm-lock.yaml", "pnpm exec tsc --noEmit"),
                                   ("yarn.lock", "yarn tsc --noEmit"),
                                   ("bun.lock", "bun run tsc --noEmit")):
            with self.subTest(lockfile=lockfile), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                manifest(root, name="app", devDependencies={"typescript": "5.8.2"})
                write(root, lockfile, "")
                data = facts(root)
                self.assertEqual(data["checks"]["typecheck"], expected)
                self.assertTrue(any("fallback" in note for note in data["notes"]))

    def test_no_typecheck_without_typescript(self):
        manifest(self.root, name="app", scripts={"lint": "eslint ."})
        self.assertIsNone(facts(self.root)["checks"]["typecheck"])

    def test_npm_placeholder_test_is_skipped(self):
        manifest(self.root, name="app",
                 scripts={"test": 'echo "Error: no test specified" && exit 1'})
        data = facts(self.root)
        self.assertIsNone(data["checks"]["test"])
        self.assertTrue(any("placeholder" in note for note in data["notes"]))

    def test_missing_script_is_reported_not_invented(self):
        manifest(self.root, name="app", scripts={"test": "vitest"})
        data = facts(self.root)
        self.assertIsNone(data["checks"]["lint"])
        self.assertIsNone(data["checks"]["build"])
        out = run(self.root).stdout
        self.assertIn("lint: missing (no lint script)", out)

    def test_install_command_when_node_modules_is_missing(self):
        for lockfile, command in (("package-lock.json", "npm ci"),
                                  ("pnpm-lock.yaml", "pnpm install --frozen-lockfile"),
                                  ("yarn.lock", "yarn install --frozen-lockfile"),
                                  ("bun.lock", "bun install --frozen-lockfile")):
            with self.subTest(lockfile=lockfile), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                manifest(root, name="app")
                write(root, lockfile, "")
                self.assertEqual(facts(root)["install"], command)
        manifest(self.root, name="app")
        self.assertEqual(facts(self.root)["install"], "npm install")

    def test_yarn_berry_installs_immutable(self):
        manifest(self.root, name="app")
        write(self.root, "yarn.lock", "")
        write(self.root, ".yarnrc.yml", "nodeLinker: node-modules\n")
        self.assertEqual(facts(self.root)["install"], "yarn install --immutable")

    def test_no_install_when_node_modules_exists(self):
        manifest(self.root, name="app")
        (self.root / "node_modules").mkdir()
        self.assertIsNone(facts(self.root)["install"])
        self.assertNotIn("install first", run(self.root).stdout)


class OutputTest(StackTestCase):
    def test_json_matches_the_text(self):
        manifest(self.root, name="app", engines={"node": ">=20"},
                 devDependencies={"typescript": "5.8.2"}, scripts={"lint": "eslint ."})
        write(self.root, "yarn.lock", "")
        data = facts(self.root)
        text = run(self.root).stdout
        self.assertIn("package manager: %s" % data["manager"], text)
        self.assertIn("node: %s" % data["node"]["version"], text)
        self.assertIn("lint: %s" % data["checks"]["lint"], text)
        self.assertIn("install first: %s" % data["install"], text)

    def test_no_package_json_exits_2(self):
        for extra in ((), ("--json",)):
            with self.subTest(args=extra):
                out = run(self.root, *extra)
                self.assertEqual(out.returncode, 2)
                self.assertIn("no Node.js project", out.stderr)
                self.assertIn(str(self.root), out.stderr)

    def test_malformed_package_json_exits_2_without_a_traceback(self):
        write(self.root, "package.json", "{ not json")
        out = run(self.root)
        self.assertEqual(out.returncode, 2)
        self.assertIn("package.json", out.stderr)
        self.assertNotIn("Traceback", out.stderr)

    def test_package_json_that_is_not_an_object_exits_2(self):
        write(self.root, "package.json", "[]")
        out = run(self.root)
        self.assertEqual(out.returncode, 2)
        self.assertNotIn("Traceback", out.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
