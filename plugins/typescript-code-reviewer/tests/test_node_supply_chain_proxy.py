#!/usr/bin/env python3
"""Smoke tests: Node supply chain, reverse proxy and container health checks."""

from __future__ import annotations

import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
REFS = PLUGIN.parent / "_shared" / "skills" / "typescript-review" / "references"
GUIDE = REFS / "node-best-practices.md"
NODE = REFS / "node.md"
README = PLUGIN / "README.md"
NPM = "https://docs.npmjs.com/"
EXPRESS = "https://expressjs.com/en/guide/behind-proxies.html"
DOCKER = "https://docs.docker.com/reference/dockerfile/#healthcheck"
K8S = "https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/"

# (file, title, source link, phrases that name what is exempt or what fails)
CHECKS = [
    (NODE, "A dependency installed from git, a URL or a tarball", NPM + "cli/v11/using-npm/scripts",
     ("full commit SHA", "`prepare`", "`workspace:`", "`allow-git`", "next lock update", "npm 12", "already in `.npmrc`")),
    (NODE, "An install script that runs on someone else's machine", NPM + "cli/v11/using-npm/scripts",
     ('"hasInstallScript": true', "`allowScripts`", "`prepare`", "npm 12", "`dangerously-allow-all-scripts`", "npm 11", "a `false` denial is not a finding")),
    (NODE, "A publish with no provenance", NPM + "generating-provenance-statements",
     ("`--provenance`", "`permissions: id-token: write`", "trusted publishing", "private source repository", "self-hosted runner")),
    (NODE, "`trust proxy` missing behind a proxy", EXPRESS, ("`req.ip`", "one rate-limit bucket", "directly")),
    (NODE, "A `trust proxy` setting that trusts what the client sends", EXPRESS,
     ("`X-Forwarded-For`", "hop count", "overwrites", "append")),
    (NODE, "A health check that cannot succeed", DOCKER, ("`curl`", "`unhealthy`", "`node -e`")),
    (NODE, "No health signal for a new service", K8S, ("`readinessProbe`", "ignores", "`condition: service_healthy`", "does not hold back the dependent", "load balancer", "worker")),
]


def check(path: Path, title: str) -> str:
    found = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.startswith("- **%s" % title)]
    assert len(found) == 1, "%r appears %d times in %s" % (title, len(found), path.name)
    return found[0]


class Tests(unittest.TestCase):
    def test_each_check_names_a_failure_a_source_and_what_is_exempt(self):
        for path, title, link, phrases in CHECKS:
            line = check(path, title)
            for phrase in ("Failure:", link) + phrases:
                with self.subTest(check=title, phrase=phrase):
                    self.assertIn(phrase, line)

    def test_wrong_exemptions_are_gone(self):
        git = check(NODE, "A dependency installed from git, a URL or a tarball")
        self.assertNotIn("to `root` are not findings", git)
        self.assertNotIn("local tarball", git)

    def test_what_is_left_to_other_checks_is_said(self):
        text = " ".join(GUIDE.read_text(encoding="utf-8").split())
        self.assertIn("`npm ci`", text)  # the install-from-lockfile check already exists
        self.assertIn("No limit on body size", text)

    def test_each_section_says_when_it_applies(self):
        text = " ".join(NODE.read_text(encoding="utf-8").split())
        for phrase in ("Apply this section when the changed paths include `package.json`, a lockfile, `.npmrc` or a CI workflow",
                       "Apply this section when the changed paths include a `Dockerfile`, a compose file or a deploy manifest"):
            self.assertIn(phrase, text)

    def test_readme_names_the_coverage(self):
        text = " ".join(README.read_text(encoding="utf-8").split())
        for word in ("install scripts", "`trust proxy`", "provenance", "health check"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
