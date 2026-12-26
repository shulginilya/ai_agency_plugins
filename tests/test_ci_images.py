#!/usr/bin/env python3
"""CI's service containers come from a registry other than Docker Hub (#266): on 2026-12-16 Docker Hub
refused GitHub's runners, and every database job went red before a test ran."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CI = ROOT / ".github" / "workflows" / "ci.yml"
DOCKER_HUB = {"docker.io", "index.docker.io", "registry-1.docker.io"}
MIRROR = "public.ecr.aws/docker/library/postgres:17"


def images(text: str):
    """(job, image) for every container image in a workflow, read line by line: no YAML library needed."""
    job, found = None, []
    for line in text.splitlines():
        top = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if top:
            job = top.group(1)
        image = re.match(r"^\s+image:\s*['\"]?([^'\"\s#]+)", line)
        if image:
            found.append((job, image.group(1)))
    return found


def from_docker_hub(image: str) -> bool:
    """True for a name Docker resolves on Docker Hub: no registry host first (postgres:17,
    library/postgres:17), or Docker Hub's own hosts."""
    first, _, rest = image.partition("/")
    if not rest:
        return True
    if first in DOCKER_HUB:
        return True
    return not ("." in first or ":" in first or first == "localhost")


class DockerHubTests(unittest.TestCase):
    def test_a_docker_hub_name_is_recognised(self):
        for image in ("postgres:17", "library/postgres:17", "docker.io/library/postgres:17",
                      "registry-1.docker.io/library/postgres:17", "someone/app:1"):
            with self.subTest(image=image):
                self.assertTrue(from_docker_hub(image))
        for image in (MIRROR, "ghcr.io/owner/app:1", "localhost:5000/app", "localhost/app"):
            with self.subTest(image=image):
                self.assertFalse(from_docker_hub(image))

    def test_images_are_read_with_their_job(self):
        text = "jobs:\n  db:\n    services:\n      postgres:\n        image: postgres:17\n  other:\n" \
               "    container:\n      image: 'ghcr.io/a/b:1'\n"
        self.assertEqual(images(text), [("db", "postgres:17"), ("other", "ghcr.io/a/b:1")])


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.found = images(CI.read_text(encoding="utf-8"))

    def test_no_container_comes_from_docker_hub(self):
        self.assertTrue(self.found, "no image found in ci.yml: the reader is out of step with the file")
        hub = ["%s: %s" % pair for pair in self.found if from_docker_hub(pair[1])]
        self.assertEqual(hub, [], "pull these from a mirror, not Docker Hub")

    def test_the_database_jobs_use_the_mirror(self):
        by_job = dict(self.found)
        self.assertEqual(by_job.get("db"), MIRROR)
        self.assertEqual(len(self.found), 1, "one throwaway Postgres for every plugin's database tests (#268)")


def job(text: str, name: str) -> str:
    """The text of one top-level job, up to the next one."""
    start = text.index("\n  %s:\n" % name)
    rest = re.search(r"\n  [A-Za-z0-9_-]+:\n", text[start + 1:])
    return text[start:start + 1 + rest.start()] if rest else text[start:]


def step(job_text: str, marker: str) -> str:
    """The step whose text holds marker."""
    for part in job_text.split("\n      - ")[1:]:
        if marker in part:
            return part
    raise AssertionError("no step holds %s" % marker)


class DatabaseJobTests(unittest.TestCase):
    """One db job runs every plugin's database tests, each on its own driver, and gates publishing (#268)."""
    PLUGINS = (
        ("plugins/memory/tests/test_postgres.py", "plugins/_shared/skills/memory-keeping/scripts/requirements.txt",
         "driver", "AI_AGENCY_MEMORY_TEST"),
        ("plugins/postgres/tests/test_postgres.py", "plugins/_shared/skills/postgres-layer/scripts/requirements.txt",
         "pgdriver", "AI_AGENCY_PG_TEST"),
    )

    def setUp(self):
        self.text = CI.read_text(encoding="utf-8")
        self.db = job(self.text, "db")

    def test_the_old_jobs_are_gone(self):
        for name in ("memory-db", "postgres-db"):
            self.assertNotIn("\n  %s:" % name, self.text)

    def test_each_plugin_runs_on_its_own_driver_and_must_not_skip(self):
        for tests, requirements, folder, env in self.PLUGINS:
            with self.subTest(tests=tests):
                install = step(self.db, requirements)
                self.assertIn('--target "$RUNNER_TEMP/%s"' % folder, install)
                run = step(self.db, "run: python %s" % tests)
                self.assertIn("PYTHONPATH: ${{ runner.temp }}/%s\n" % folder, run + "\n")
                self.assertIn("%s_URI: postgresql://ci:throwaway@127.0.0.1:5432/postgres" % env, run)
                self.assertIn('%s_REQUIRED: "1"' % env, run)
        self.assertNotIn("continue-on-error", self.db)

    def test_nothing_is_published_unless_the_db_job_passed(self):
        for name in ("marketplace", "publish"):
            with self.subTest(job=name):
                self.assertIn("needs: [check, db]", job(self.text, name))


if __name__ == "__main__":
    unittest.main()
