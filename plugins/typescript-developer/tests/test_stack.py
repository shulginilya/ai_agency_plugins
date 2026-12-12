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


def fixture_root(tmp: str) -> Path:
    """A fixture folder that is its own repository, so stack.py's parent search stops there."""
    root = Path(tmp)
    (root / ".git").mkdir()
    return root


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
        self.root = fixture_root(self.tmp.name)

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
                root = fixture_root(tmp)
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
        write(self.root, "pnpm-lock.yaml", "")
        manifest(self.root, name="root", private=True)
        app = self.root / "apps" / "web"
        manifest(app, name="web")
        data = facts(app)
        self.assertEqual(data["manager"], "pnpm")
        self.assertEqual(data["lockfile"], "../../pnpm-lock.yaml")
        self.assertEqual(data["install_dir"], "../..")
        self.assertIn("(in ../..)", run(app).stdout)

    def test_package_manager_field_at_the_workspace_root(self):
        manifest(self.root, name="root", private=True, packageManager="pnpm@9.0.0")
        app = self.root / "packages" / "api"
        manifest(app, name="api")
        data = facts(app)
        self.assertEqual(data["manager"], "pnpm")
        self.assertEqual(data["install"], "pnpm install")  # no lockfile yet: a frozen install would fail

    def test_without_a_lockfile_installs_are_not_frozen(self):
        for manager, command in (("pnpm", "pnpm install"), ("yarn", "yarn install"), ("bun", "bun install")):
            with self.subTest(manager=manager), tempfile.TemporaryDirectory() as tmp:
                root = fixture_root(tmp)
                manifest(root, name="app", packageManager="%s@1.0.0" % manager)
                self.assertEqual(facts(root)["install"], command)

    def test_no_lockfile_falls_back_to_npm_and_says_so(self):
        manifest(self.root, name="app")
        data = facts(self.root)
        self.assertEqual(data["manager"], "npm")
        self.assertIsNone(data["lockfile"])
        self.assertTrue(any("no lockfile" in note for note in data["notes"]))


class SearchBoundaryTest(unittest.TestCase):
    """The parent search stops at the repository root, and without one it stays in the package folder."""

    def outer(self, tmp: str) -> Path:
        outer = Path(tmp)
        write(outer, "package-lock.json", "{}")
        (outer / "node_modules").mkdir()
        write(outer, ".nvmrc", "18\n")
        return outer

    def assert_isolated(self, package: Path) -> None:
        data = facts(package)
        self.assertIsNone(data["lockfile"])
        self.assertEqual(data["install"], "npm install")
        self.assertEqual(data["node"], {"version": None, "source": None})

    def test_stops_at_the_repository_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            outer = self.outer(tmp)
            repo = outer / "repo"
            (repo / ".git").mkdir(parents=True)
            manifest(repo, name="app")
            self.assert_isolated(repo)

    def test_without_a_repository_only_the_package_folder_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            if any((folder / ".git").exists() for folder in Path(tmp).resolve().parents):
                self.skipTest("the temp folder is inside a git repository")
            project = self.outer(tmp) / "proj"
            manifest(project, name="app")
            self.assert_isolated(project)

class NodeVersionTest(StackTestCase):
    def test_nvmrc_when_engines_is_missing(self):
        manifest(self.root, name="app")
        write(self.root, ".nvmrc", "22\n")
        self.assertEqual(facts(self.root)["node"], {"version": "22", "source": ".nvmrc"})

    def test_node_version_file(self):
        manifest(self.root, name="app")
        write(self.root, ".node-version", "v20.11.1\n")
        self.assertEqual(facts(self.root)["node"], {"version": "v20.11.1", "source": ".node-version"})

    def test_nvmrc_wins_over_node_version(self):
        manifest(self.root, name="app")
        write(self.root, ".nvmrc", "22\n")
        write(self.root, ".node-version", "20\n")
        self.assertEqual(facts(self.root)["node"], {"version": "22", "source": ".nvmrc"})

    def test_nvmrc_at_the_workspace_root(self):
        write(self.root, ".nvmrc", "22\n")
        app = self.root / "apps" / "web"
        manifest(app, name="web")
        self.assertEqual(facts(app)["node"], {"version": "22", "source": "../../.nvmrc"})

    def test_utf16_nvmrc_is_read_not_a_crash(self):
        manifest(self.root, name="app")
        (self.root / ".nvmrc").write_bytes("20\r\n".encode("utf-16"))  # PowerShell 5.1's `echo 20 > .nvmrc`
        out = run(self.root, "--json")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["node"]["version"], "20")

    def test_unreadable_nvmrc_is_skipped_with_a_note(self):
        manifest(self.root, name="app")
        (self.root / ".nvmrc").write_bytes(b"\xff\xfe\x00\xd8")  # a broken UTF-16 surrogate
        out = run(self.root, "--json")
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertIsNone(data["node"]["version"])
        self.assertTrue(any(".nvmrc" in note for note in data["notes"]))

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

    def test_areas_declared_at_the_workspace_root(self):
        manifest(self.root, name="root", private=True, workspaces=["packages/*"],
                 devDependencies={"typescript": "^5.6.0"})
        write(self.root, "yarn.lock", "")
        web = self.root / "packages" / "web"
        manifest(web, name="web", dependencies={"react": "^19.1.0"})
        write(web, "tsconfig.json", '{"include": ["src"]}')
        data = facts(web)
        self.assertEqual(data["typescript"], "^5.6.0")
        self.assertEqual(data["react"], "^19.1.0")
        self.assertEqual(data["references"], ["node.md", "typescript.md", "react.md"])
        self.assertEqual(data["checks"]["typecheck"], "yarn tsc --noEmit")

    def test_plain_js_package_in_a_typescript_workspace(self):
        manifest(self.root, name="root", private=True, workspaces=["packages/*"],
                 devDependencies={"typescript": "^5.6.0"})
        scripts = self.root / "packages" / "scripts"
        manifest(scripts, name="scripts")
        data = facts(scripts)
        self.assertIsNone(data["typescript"])
        self.assertIsNone(data["checks"]["typecheck"])  # tsc with no tsconfig prints its help and exits 1
        self.assertEqual(data["references"], ["node.md"])

    def test_package_using_the_workspace_root_tsconfig(self):
        manifest(self.root, name="root", private=True, workspaces=["packages/*"],
                 devDependencies={"typescript": "^5.6.0"})
        write(self.root, "tsconfig.json", '{"include": ["packages/*/src"]}')  # tsc finds it from packages/api
        api = self.root / "packages" / "api"
        manifest(api, name="api")
        write(api, "src/index.ts", "export const x = 1;\n")
        data = facts(api)
        self.assertEqual(data["typescript"], "^5.6.0")
        self.assertEqual(data["checks"]["typecheck"], "npx --no tsc --noEmit")
        self.assertEqual(data["references"], ["node.md", "typescript.md"])
        manifest(api, name="api", devDependencies={"typescript": "^5.6.0"})
        data = facts(api)
        self.assertEqual(data["checks"]["typecheck"], "npx --no tsc --noEmit")
        self.assertFalse(any("no tsconfig.json" in note for note in data["notes"]))

    def test_plain_js_package_under_a_root_solution_config(self):
        manifest(self.root, name="root", private=True, workspaces=["packages/*"],
                 devDependencies={"typescript": "^5.6.0"})
        write(self.root, "tsconfig.json", '{"files": [], "references": [{"path": "packages/api"}]}')
        write(self.root, "packages/api/tsconfig.json", '{"include": ["src"]}')
        manifest(self.root / "packages" / "api", name="api")
        legacy = self.root / "packages" / "legacy"
        manifest(legacy, name="legacy")
        data = facts(legacy)
        self.assertIsNone(data["typescript"])
        self.assertIsNone(data["checks"]["typecheck"])  # tsc --noEmit there finds no files and always passes
        self.assertEqual(data["references"], ["node.md"])
        api = facts(self.root / "packages" / "api")  # its own tsconfig still counts the root's typescript
        self.assertEqual(api["typescript"], "^5.6.0")
        self.assertEqual(api["checks"]["typecheck"], "npx --no tsc --noEmit")

    def test_package_outside_the_root_workspaces(self):
        manifest(self.root, name="backend", workspaces=["packages/*"],
                 dependencies={"react": "^19.1.0"}, devDependencies={"typescript": "^5.6.0"})
        write(self.root, "tsconfig.json", '{"include": ["src"]}')
        tools = self.root / "tools"
        manifest(tools, name="tools")
        data = facts(tools)
        self.assertIsNone(data["typescript"])
        self.assertIsNone(data["react"])
        self.assertIsNone(data["checks"]["typecheck"])  # the root's tsc would check the backend, not tools/

    def test_root_without_workspaces_is_not_a_workspace_root(self):
        manifest(self.root, name="backend", devDependencies={"typescript": "^5.6.0"})
        write(self.root, "tsconfig.json", "{}")
        tools = self.root / "tools"
        manifest(tools, name="tools")
        self.assertIsNone(facts(tools)["typescript"])

    def test_workspace_forms(self):
        for kind in ("object", "pnpm"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = fixture_root(tmp)
                if kind == "object":
                    manifest(root, name="root", workspaces={"packages": ["apps/*"]},
                             devDependencies={"typescript": "^5.6.0"})
                else:
                    manifest(root, name="root", devDependencies={"typescript": "^5.6.0"})
                    write(root, "pnpm-workspace.yaml", "packages:\n  - 'apps/*'\n  - \"!apps/skip\"\n")
                write(root, "tsconfig.json", '{"include": ["apps/*/src"]}')
                web = root / "apps" / "web"
                manifest(web, name="web")
                self.assertEqual(facts(web)["typescript"], "^5.6.0")
                if kind == "pnpm":
                    skip = root / "apps" / "skip"
                    manifest(skip, name="skip")
                    self.assertIsNone(facts(skip)["typescript"])  # excluded by the ! pattern

    def test_typescript_without_a_tsconfig_gets_no_tsc_fallback(self):
        manifest(self.root, name="app", devDependencies={"typescript": "5.8.2"})
        data = facts(self.root)
        self.assertIsNone(data["checks"]["typecheck"])
        self.assertTrue(any("no tsconfig.json" in note for note in data["notes"]))

    def test_unreadable_parent_manifest_is_skipped(self):
        write(self.root, "package.json", "{ not json")
        web = self.root / "packages" / "web"
        manifest(web, name="web")
        out = run(web)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_references_follow_the_areas(self):
        manifest(self.root, name="api", devDependencies={"typescript": "5.8.2"})
        write(self.root, "tsconfig.json", "{}")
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
                root = fixture_root(tmp)
                manifest(root, name="app", devDependencies={"typescript": "5.8.2"})
                write(root, "tsconfig.json", '{"include": ["src"]}')
                write(root, lockfile, "")
                data = facts(root)
                self.assertEqual(data["checks"]["typecheck"], expected)
                self.assertTrue(any("fallback" in note for note in data["notes"]))

    def test_solution_style_tsconfig_builds_its_references(self):
        manifest(self.root, name="app", devDependencies={"typescript": "~5.8.3"},
                 scripts={"build": "tsc -b && vite build"})
        write(self.root, "tsconfig.json", '{\n  // the Vite React template\n'
                                          '  "$schema": "https://json.schemastore.org/tsconfig",\n  "files": [],\n'
                                          '  "references": [{"path": "./tsconfig.app.json"},'
                                          ' {"path": "./tsconfig.node.json"},],\n}\n')
        data = facts(self.root)
        self.assertEqual(data["checks"]["typecheck"], "npx --no tsc -b")
        self.assertTrue(any("tsc -b" in note and "build output" in note for note in data["notes"]))

    def test_include_empty_solution_config_builds_its_references(self):
        manifest(self.root, name="app", devDependencies={"typescript": "5.8.2"})
        write(self.root, "tsconfig.json", '{"include": [], "references": [{"path": "./tsconfig.app.json"}]}')
        self.assertEqual(facts(self.root)["checks"]["typecheck"], "npx --no tsc -b")

    def test_tsconfig_with_inputs_and_references_keeps_no_emit(self):
        manifest(self.root, name="app", devDependencies={"typescript": "5.8.2"})
        write(self.root, "tsconfig.json", '{"include": ["src"], "references": [{"path": "../shared"}]}')
        self.assertEqual(facts(self.root)["checks"]["typecheck"], "npx --no tsc --noEmit")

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
                root = fixture_root(tmp)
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
        manifest(self.root, name="app", engines={"node": ">=20"}, dependencies={"react": "^19.1.0"},
                 devDependencies={"typescript": "5.8.2"}, scripts={"lint": "eslint .", "test": "vitest"})
        write(self.root, "tsconfig.json", "{}")
        write(self.root, "yarn.lock", "")
        data = facts(self.root)
        text = run(self.root).stdout
        self.assertIn("package manager: %s" % data["manager"], text)
        self.assertIn("node: %s" % data["node"]["version"], text)
        self.assertIn("typescript: %s" % data["typescript"], text)
        self.assertIn("react: %s" % data["react"], text)
        for name, command in data["checks"].items():
            self.assertIn("  %s: %s" % (name, command or "missing (no %s script)" % name), text)
        self.assertIn("install first: %s" % data["install"], text)
        self.assertIn("references: %s" % ", ".join(data["references"]), text)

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
