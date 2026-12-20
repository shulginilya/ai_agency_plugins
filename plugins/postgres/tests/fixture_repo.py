"""A small plugins repo to seed the registry from: two crew members, a replacement and a shared skill."""

from __future__ import annotations

import json
from pathlib import Path

SKILL = "---\nname: %s\ndescription: %s\nlicense: MIT\nmetadata:\n  author: someone\n  version: \"%s\"\n---\n\n# Body\n"
AGENT = "---\nname: %s\ndescription: Does one pass: reads only.\nmodel: sonnet\neffort: medium\ntools: Read, Grep\n---\n\nBody\n"
MEMBERS = {"roles": {"developer": {"title": "Developer", "default": "developer", "steps": {}},
                     "qa": {"title": "QA Engineer", "default": "qa", "steps": {}}},
           "plugins": {"other-qa": {"role": "qa", "steps": {}}}}


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def skill(root: Path, plugin: str, name: str, version: str = "0.1.0", description: str = "Does a thing.") -> Path:
    return write(root / "plugins" / plugin / "skills" / name / "SKILL.md", SKILL % (name, description, version))


def agent(root: Path, plugin: str, name: str) -> Path:
    return write(root / "plugins" / plugin / "agents" / (name + ".md"), AGENT % name)


def manifest(root: Path, plugin: str, **fields) -> Path:
    data = dict({"name": plugin, "version": "0.1.0", "description": "The %s plugin." % plugin}, **fields)
    return write(root / "plugins" / plugin / "plugin.json", json.dumps(data))


def members(root: Path, data=MEMBERS) -> Path:
    return write(root / "plugins" / "_shared" / "skills" / "crew-workflow" / "scripts" / "members.json",
                 json.dumps(data))


def roster(root: Path, roles, **more) -> Path:
    return write(root / ".claude" / "crew.json", json.dumps(dict({"roles": roles}, **more)))


def crews(root: Path, data) -> Path:
    return write(root / "plugins" / "_shared" / "skills" / "crew-workflow" / "scripts" / "crews.json", json.dumps(data))


def specialist(root: Path) -> None:
    """A second developer, on the default crew, and a crew where it is the only one."""
    manifest(root, "ts-developer", crew={"role": "developer", "specialty": "typescript"})
    skill(root, "ts-developer", "typing")
    agent(root, "ts-developer", "typist")
    data = json.loads(json.dumps(MEMBERS))
    data["roles"]["developer"]["specialists"] = ["ts-developer"]
    members(root, data)
    crews(root, {"default": {"description": "Everyone.", "roles": {}},
                 "typescript": {"description": "For TypeScript.", "roles": {"developer": "ts-developer"}}})


def make(root: Path) -> Path:
    write(root / "tools" / "apkit" / "__main__.py", "")
    skill(root, "_shared", "crew-workflow")
    skill(root, "_shared", "tickets")
    members(root)
    manifest(root, "developer", crew={"role": "developer"}, shared_skills=["tickets"])
    skill(root, "developer", "building")
    agent(root, "developer", "implementer")
    manifest(root, "qa", crew={"role": "qa"}, shared_skills=["tickets"])
    skill(root, "qa", "testing")
    manifest(root, "other-qa", crew={"role": "qa"})
    skill(root, "other-qa", "other-testing")
    agent(root, "other-qa", "checker")
    manifest(root, "_template")
    skill(root, "_template", "example-skill")
    return root
