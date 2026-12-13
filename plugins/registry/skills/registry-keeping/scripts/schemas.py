"""The JSON Schema for each registry resource, and a validator for the part of JSON Schema they use.

The schemas in ../schemas/ are plain draft 2020-12 documents, so any JSON Schema tool can check a
registry file outside this plugin. The validator here needs no package: it covers type, required,
properties, additionalProperties: false, items, pattern, minLength and maxLength, which is all the
schemas use. A schema keyword it does not know is an error, not a silent pass.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"
KINDS = ("skill", "agent", "role", "crew")
KNOWN = {"$schema", "$id", "title", "description", "type", "required", "properties",
         "additionalProperties", "items", "pattern", "minLength", "maxLength"}
TYPES = {"object": dict, "array": list, "string": str}


class Invalid(Exception):
    """A record does not match its schema. The message names each field path."""


def load(kind: str) -> Dict[str, Any]:
    if kind not in KINDS:
        raise KeyError("no schema for %r: one of %s" % (kind, ", ".join(KINDS)))
    return json.loads((SCHEMA_DIR / ("%s.json" % kind)).read_text(encoding="utf-8"))


def _ecma(pattern: str) -> str:
    """The pattern with a closing $ meaning the end of the string, as in ECMA-262 (JSON Schema's regex
    dialect): Python's $ also matches before a final newline."""
    if pattern.endswith("$") and not pattern.endswith("\\$"):
        return pattern[:-1] + r"\Z"
    return pattern


def _check(schema: Dict[str, Any], value: Any, path: str, out: List[str]) -> None:
    unknown = set(schema) - KNOWN
    if unknown:
        raise ValueError("schema keyword not supported here: %s" % ", ".join(sorted(unknown)))
    expected = schema.get("type")
    if expected:
        python = TYPES[expected]
        if not isinstance(value, python) or isinstance(value, bool):
            out.append("%s: expected %s %s" % (path, "an" if expected[0] in "aeiou" else "a", expected))
            return
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            out.append("%s: shorter than %d characters" % (path, schema["minLength"]))
        elif "maxLength" in schema and len(value) > schema["maxLength"]:
            out.append("%s: longer than %d characters" % (path, schema["maxLength"]))
        elif "pattern" in schema and not re.search(_ecma(schema["pattern"]), value):
            out.append("%s: does not match %s" % (path, schema["pattern"]))
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for field in schema.get("required", []):
            if field not in value:
                out.append("%s/%s: required" % (path, field))
        for field, item in value.items():
            if field in properties:
                _check(properties[field], item, "%s/%s" % (path, field), out)
            elif schema.get("additionalProperties") is False:
                out.append("%s/%s: not allowed" % (path, field))
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            _check(schema["items"], item, "%s/%d" % (path, index), out)


def errors(kind: str, record: Any) -> List[str]:
    """Every way the record fails its kind's schema, each as '<JSON pointer>: <problem>'; [] when it is valid."""
    out: List[str] = []
    _check(load(kind), record, "", out)
    return out


def validate(kind: str, record: Any) -> None:
    problems = errors(kind, record)
    if problems:
        raise Invalid("%s: %s" % (kind, "; ".join(problems)))
