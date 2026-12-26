"""A JSON Schema validator for the part of draft 2020-12 that plugin schemas use, with no package.

It covers type (object, array, string, integer, boolean), required, properties,
additionalProperties: false, items, enum, pattern, minLength and maxLength. A keyword it does not
know is an error, never a silent pass. Patterns follow ECMA-262, as JSON Schema does: a closing $
is the end of the string, so a trailing newline does not slip through. Each problem names its
field as a JSON pointer: "/roles/0/member: required".
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List


KNOWN = {"$schema", "$id", "title", "description", "type", "required", "properties",
         "additionalProperties", "items", "enum", "pattern", "minLength", "maxLength"}
TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}


class Invalid(Exception):
    """A record does not match its schema. The message names each field path."""


def load(path) -> Dict[str, Any]:
    """A JSON Schema file."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _ecma(pattern: str) -> str:
    """The pattern as ECMA-262 (JSON Schema's regex dialect) reads it: every $ outside a character class is
    the end of the string (Python's also matches before a final newline)."""
    out, escaped, in_class = [], False, False
    for char in pattern:
        if escaped:
            out.append(char)
            escaped = False
        elif char == "\\":
            out.append(char)
            escaped = True
        elif in_class:
            out.append(char)
            in_class = char != "]"
        elif char == "[":
            out.append(char)
            in_class = True
        elif char == "$":
            out.append(r"\Z")
        else:
            out.append(char)
    return "".join(out)


def _supported(schema: Any, path: str = "") -> None:
    """Refuse, before any record is checked, a schema this validator would not fully enforce."""
    where = path or "/"
    if not isinstance(schema, dict):
        raise ValueError("schema at %s is not an object" % where)
    unknown = set(schema) - KNOWN
    if unknown:
        raise ValueError("schema keyword not supported here at %s: %s" % (where, ", ".join(sorted(unknown))))
    if "type" in schema and (not isinstance(schema["type"], str) or schema["type"] not in TYPES):
        raise ValueError("schema type not supported here at %s: %r" % (where, schema["type"]))
    if "additionalProperties" in schema and schema["additionalProperties"] is not False:
        raise ValueError("only additionalProperties: false is supported here, at %s" % where)
    for name, sub_schema in schema.get("properties", {}).items():
        _supported(sub_schema, "%s/properties/%s" % (path, name))
    if "items" in schema:
        _supported(schema["items"], "%s/items" % path)


def _same(value: Any, choice: Any) -> bool:
    """JSON equality: true is not 1, at any depth, while 1 and 1.0 are one number."""
    number = (int, float)
    if isinstance(value, number) and isinstance(choice, number) and not isinstance(value, bool) \
            and not isinstance(choice, bool):
        return value == choice
    if type(value) is not type(choice):
        return False
    if isinstance(value, list):
        return len(value) == len(choice) and all(_same(a, b) for a, b in zip(value, choice))
    if isinstance(value, dict):
        return value.keys() == choice.keys() and all(_same(value[k], choice[k]) for k in value)
    return value == choice


def _check(schema: Dict[str, Any], value: Any, path: str, out: List[str]) -> None:
    unknown = set(schema) - KNOWN
    if unknown:
        raise ValueError("schema keyword not supported here: %s" % ", ".join(sorted(unknown)))
    expected = schema.get("type")
    if expected:
        python = TYPES[expected]
        if not isinstance(value, python) or (isinstance(value, bool) and expected != "boolean"):
            out.append("%s: expected %s %s" % (path, "an" if expected[0] in "aeiou" else "a", expected))
            return
    if "enum" in schema and not any(_same(value, choice) for choice in schema["enum"]):
        out.append("%s: not one of %s" % (path, ", ".join(json.dumps(v) for v in schema["enum"])))
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            out.append("%s: shorter than %d characters" % (path, schema["minLength"]))
        elif "maxLength" in schema and len(value) > schema["maxLength"]:
            out.append("%s: longer than %d characters" % (path, schema["maxLength"]))
        elif "pattern" in schema and not re.search(_ecma(schema["pattern"]), value, re.ASCII):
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


def errors(schema: Dict[str, Any], record: Any) -> List[str]:
    """Every way the record fails the schema, each as '<JSON pointer>: <problem>'; [] when it is valid."""
    _supported(schema)
    out: List[str] = []
    _check(schema, record, "", out)
    return out


def validate(schema: Dict[str, Any], record: Any) -> None:
    problems = errors(schema, record)
    if problems:
        raise Invalid("%s: %s" % (schema.get("title", "record"), "; ".join(problems)))
