#!/usr/bin/env python3
"""Apply a plugin's numbered SQL migrations to its own Postgres schema.

    pgmigrate.py --schema NAME --migrations DIR

Any plugin that borrows the postgres-layer skill calls this with its own schema name and folder.
Each NNNN_<what>.sql file is applied once, in order, whole, in one transaction together with its
row in <schema>.schema_migrations, so a file that fails leaves nothing behind. A file edited after
it was applied is refused: put the change in a new numbered file. Running it again applies nothing.

Exit 0: applied, or up to date. Exit 1: it could not, and says why, never with the connection
string or its password.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path
from typing import List, Mapping, Optional, Tuple

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pgconfig  # noqa: E402

NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}\Z")  # lowercase, digits and _: always quoted in SQL
FILE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql\Z")
NO_CONNECTION = ("No database: set %s, or run the plugin's setup command first, then run this again."
                 % pgconfig.ENV_URI)
NO_DRIVER = "The Postgres driver is not installed: run the plugin's setup command first, then run this again."


class Refused(Exception):
    """The migrations cannot be applied. The message is safe to show."""


def schema_name(name: str) -> str:
    if not NAME.match(name or "") or name.startswith("pg_") or name in ("public", "information_schema"):
        raise Refused("%r is not a schema name a plugin may own: lowercase letters, digits and _, "
                      "starting with a letter, and not public" % name)
    return name


def migrations(folder: Path) -> List[Tuple[str, str, str, str]]:
    """(version, file name, checksum, text) for each numbered .sql file, in order. Any other .sql name is refused."""
    if not folder.is_dir():
        raise Refused("there is no migrations folder at %s" % folder)
    out = []
    for path in sorted(folder.glob("*.sql")):
        match = FILE.match(path.name)
        if not match:
            raise Refused("%s is not named NNNN_<what>.sql" % path.name)
        # one checksum however the file was checked out: CRLF on Windows, a byte order mark
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        out.append((match.group(1), path.name, hashlib.sha256(raw).hexdigest(), raw.decode("utf-8")))
    return out


_DOLLAR = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
_WORD = re.compile(r"[A-Za-z0-9_$]")  # a character a name can hold: E'...' and $tag$ start only after none


_ROUTINE = re.compile(r"(?i)^CREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\b")
_ATOMIC_HOLDS = re.compile(r"(?i)^(?:SELECT|INSERT|UPDATE|DELETE|MERGE|VALUES|WITH|TABLE|RETURN)\b|^\(")


def _opens_atomic(code: str) -> bool:
    """Whether a piece of a file opens a BEGIN ATOMIC body and does not end it: the semicolons in such a body, which
    stands in no quotes, end no statement of the file. In parentheses the two words are a column and its alias."""
    depth = 0
    for found in re.finditer(r"(?i)[()]|\bBEGIN\s+ATOMIC\b", code) if _ROUTINE.match(code) else ():
        depth += {"(": 1, ")": -1}.get(found.group(), 0)
        if depth == 0 and found.group() != ")":
            return code[found.end():].strip().upper() != "END"
    return False


def _joined(pieces: List[Tuple[str, str]]) -> List[str]:
    """The statements in a text split at each semicolon, given as (text, text without what is in quotes): a BEGIN
    ATOMIC body is put together again, up to its END. One that holds anything else, or has no END, is left in
    pieces, so that nothing after it is taken for a part of it."""
    out, at = [], 0
    while at < len(pieces):
        end = at + 1
        if _opens_atomic(pieces[at][1]):
            while end < len(pieces) and _ATOMIC_HOLDS.match(pieces[end][1]):
                end += 1
            end = end + 1 if end < len(pieces) and pieces[end][1].upper() == "END" else at + 1
        out.append("; ".join(piece for piece, _ in pieces[at:end]))
        at = end
    return out


def statements(text: str) -> List[str]:
    """A migration file's statements, for a static check of what a migration touches: split at each
    semicolon outside quotes ('...', "...", $tag$...$tag$), comments and a BEGIN ATOMIC ... END body, with the
    comments dropped. The runner applies each file whole."""
    out, current, code, i = [], [], [], 0  # code: current without what is in quotes
    while i < len(text):
        char, pair = text[i], text[i:i + 2]
        if pair == "--":
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        elif pair == "/*":
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            current.append(" ")
            code.append(" ")
        elif char in "'\"":
            escapes = char == "'" and text[i - 1:i] in ("E", "e") and not _WORD.match(text[i - 2:i - 1])
            end = i + 1
            while end < len(text):  # a doubled quote stays inside; in E'...' so does a backslash-escaped one
                if escapes and text[end] == "\\":
                    end += 2
                elif text[end] == char and text[end + 1:end + 2] == char:
                    end += 2
                elif text[end] == char:
                    break
                else:
                    end += 1
            end = min(end + 1, len(text))
            current.append(text[i:end])
            code.append("''")
            i = end
        elif char == "$" and _DOLLAR.match(text, i) and not _WORD.match(text[i - 1:i] if i else ""):
            tag = _DOLLAR.match(text, i).group(0)
            end = text.find(tag, i + len(tag))
            end = len(text) if end < 0 else end + len(tag)
            current.append(text[i:end])
            code.append("''")
            i = end
        elif char == ";":
            statement = "".join(current).strip()
            if statement:
                out.append((statement, "".join(code).strip()))
            current, code, i = [], [], i + 1
        else:
            current.append(char)
            code.append(char)
            i += 1
    rest = "".join(current).strip()
    if rest:
        out.append((rest, "".join(code).strip()))
    return _joined(out)


_KINDS = re.compile(r"(?i)^(CREATE|ALTER\s+TABLE|COMMENT\s+ON|INSERT\s+INTO|UPDATE)\b")
_LEX = re.compile(r"""
    (?P<space>\s+) | (?P<line>--[^\n]*) | (?P<block>/\*.*?(?:\*/|\Z))
  | (?<![\w$])(?P<estring>[Ee]'(?:[^'\\]|\\.|'')*(?:'|\Z))
  | (?P<string>(?:(?<![\w$])[Uu]&)?'(?:[^']|'')*(?:'|\Z))
  | (?P<quoted>"(?:[^"]|"")*(?:"|\Z))
  | (?<![\w$])(?P<body>(?P<tag>\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$).*?(?:(?P=tag)|\Z))
  | (?P<word>[\w$]+) | (?P<sym>.)""", re.VERBOSE | re.DOTALL)


_ESCAPE = re.compile(r"''|\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|[0-7]{1,3}|.)", re.DOTALL)
_UNICODE = r"%s(?:%s|([0-9A-Fa-f]{4})|\+([0-9A-Fa-f]{6}))"  # each %s the escape character
_LETTERS = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def _escaped(match) -> str:
    """One E-string escape as Postgres decodes it."""
    code = match.group(1)
    if code is None:
        return "'"
    try:
        if code[0] in "xuU" and len(code) > 1:
            return chr(int(code[1:], 16))
        if code[0] in "01234567":
            return chr(int(code, 8))
    except (ValueError, OverflowError):
        return ""
    return _LETTERS.get(code, code)


def _unicode(match) -> str:
    """One U&-string escape as Postgres decodes it."""
    if match.group(1) is None and match.group(2) is None:
        return match.group(0)[0]
    try:
        return chr(int(match.group(1) or match.group(2), 16))
    except (ValueError, OverflowError):
        return ""


def _lex(text: str) -> List[tuple]:
    """SQL as (kind, value) tokens, read the way Postgres reads it: comments dropped; a string, E-string,
    U&-string, quoted name or $tag$ body is one token, its value the text inside."""
    out = []
    for match in _LEX.finditer(text):
        kind = match.lastgroup if match.lastgroup != "tag" else "body"
        value = match.group(kind)
        if kind in ("space", "line", "block"):
            continue
        if kind == "body":
            tag = match.group("tag")
            value = value[len(tag):-len(tag)] if value.endswith(tag) and len(value) >= 2 * len(tag) else value[len(tag):]
        elif kind in ("string", "estring"):
            unicode = value[:1] in "Uu" and value[1:2] == "&"
            value = value[value.index("'") + 1:-1]  # after E' or U&' as after '
            # the text Postgres reads, so SQL in it (a body, an EXECUTE string) is read again as it runs
            value = _ESCAPE.sub(_escaped, value) if kind == "estring" else value.replace("''", "'")
            kind = "unicode" if unicode else "string"
        out.append((kind, value))
    for at, (kind, value) in enumerate(out):
        if kind == "unicode":  # its escape character is \, or the one a UESCAPE after it names
            custom = _up(out, at + 1) == "UESCAPE" and at + 2 < len(out) and len(out[at + 2][1]) == 1
            escape = re.escape(out[at + 2][1] if custom else "\\")
            out[at] = ("string", re.sub(_UNICODE % (escape, escape), _unicode, value))
    return out


_TARGET_WORDS = {"TABLE", "VIEW", "TYPE", "SEQUENCE", "FUNCTION", "PROCEDURE", "REFERENCES", "INTO", "INHERIT"}
# kinds of object named right after CREATE [OR REPLACE] or ALTER; not target words anywhere else, since
# STATISTICS, for one, is also a column setting (ALTER COLUMN c SET STATISTICS 100)
_OBJECT_KINDS = {"DOMAIN", "COLLATION", "CONVERSION", "STATISTICS", "AGGREGATE", "OPERATOR"}
_DROPS = {"DROP", "TRUNCATE", "DELETE", "GRANT", "REVOKE", "SEARCH_PATH"}  # refused wherever they stand
# a statement in a function body that acts beyond the schema without naming a table in it
_BODY_DENIED = {"COPY", "SET", "RESET", "LOAD", "REASSIGN"}
_ALTER_DENIED = {"ROLE", "USER", "GROUP", "SYSTEM", "DATABASE", "DEFAULT", "EXTENSION", "SERVER", "TABLESPACE",
                 "LARGE", "SCHEMA", "LANGUAGE", "PUBLICATION", "SUBSCRIPTION", "EVENT", "FOREIGN"}
_CREATE_DENIED = _ALTER_DENIED - {"SYSTEM", "DEFAULT", "LARGE"} | {"CAST", "TRANSFORM", "ACCESS"}
# what COMMENT ON may name besides a target word: the name follows, or for the second set follows its own ON
_COMMENTED = _OBJECT_KINDS | {"COLUMN", "INDEX", "ROUTINE"}
_COMMENTED_ON = {"TRIGGER", "POLICY", "RULE", "CONSTRAINT"}
_NOT_A_NAME = {"ON", "CASCADE", "NULL", "IF"}
_ON_SKIP = {"DELETE", "UPDATE", "COMMIT", "CONFLICT", "CONSTRAINT"}  # foreign-key actions, ON COMMIT, upserts
_RULE_EVENTS = {"SELECT", "INSERT", "UPDATE", "DELETE"}
_STARTS = {"BEGIN", "ATOMIC", "THEN", "ELSE", "LOOP"}  # where a statement can start inside a body
_INNER_STARTS = {"DO", "ALSO", "INSTEAD"}  # a rule's action, also in parentheses, as a CTE is after AS
_UPDATE_AFTER = _INNER_STARTS | {"IN", "QUERY", "EXPLAIN", "ANALYZE", "VERBOSE"}  # what else an UPDATE follows
_FROM_ENDS = {"WHERE", "GROUP", "ORDER", "HAVING", "WINDOW", "LIMIT", "OFFSET", "UNION", "EXCEPT", "INTERSECT",
              "RETURNING", "SET", "DO", "CONFLICT", "FETCH", "FOR"}
_NOT_TABLE = ("extract", "substring", "trim", "overlay", "position")  # FROM inside these is an argument
_CLAUSE = {"WHERE", "JOIN", "ON", "USING", "GROUP", "ORDER", "LIMIT", "OFFSET", "LEFT", "RIGHT", "INNER", "FULL",
           "CROSS", "NATURAL", "UNION", "EXCEPT", "INTERSECT", "HAVING", "WINDOW", "RETURNING", "FOR", "LATERAL",
           "TABLESAMPLE", "REPEATABLE", "SET", "VALUES", "SELECT", "DO", "WITH", "FETCH"}


def _up(tokens: List[tuple], at: int) -> str:
    return tokens[at][1].upper() if 0 <= at < len(tokens) and tokens[at][0] == "word" else ""


def _is(tokens: List[tuple], at: int, value: str) -> bool:
    return 0 <= at < len(tokens) and tokens[at] == ("sym", value)


def _name(tokens: List[tuple], at: int):
    """The (possibly qualified) name starting at tokens[at], as text, and the index after it."""
    if at >= len(tokens) or tokens[at][0] not in ("word", "quoted") or _up(tokens, at) in _NOT_A_NAME:
        return None, at
    name, at = tokens[at][1], at + 1  # a quoted name keeps its quotes
    while _is(tokens, at, ".") and at + 1 < len(tokens) and tokens[at + 1][0] in ("word", "quoted"):
        name, at = name + "." + tokens[at + 1][1], at + 2
    return name, at


def _operator(tokens: List[tuple], at: int) -> Tuple[str, int]:
    """The (possibly qualified) operator name starting at tokens[at], as text, and the index after it."""
    name = ""
    while at < len(tokens) and not _is(tokens, at, "(") and not _is(tokens, at, ")"):
        name, at = name + tokens[at][1], at + 1
    return name, at


def _operator_options(tokens: List[tuple], at: int) -> Tuple[List[str], int]:
    """The names a CREATE OPERATOR's list at tokens[at] points at, and the index after it: its function, qualified
    or not, and any other name that is qualified. A type or a selectivity function may be a built-in one."""
    names, end = [], _closing(tokens, at)
    for index in range(at, end):
        if _is(tokens, index, "="):
            name, after = _name(tokens, index + 1)
            if _up(tokens, index + 1) == "OPERATOR" and _is(tokens, after, "("):
                names.append(_operator(tokens, after + 1)[0])
            elif name and ("." in name or _up(tokens, index - 1) in ("FUNCTION", "PROCEDURE")):
                names.append(name)
    return names, end


def _closing(tokens: List[tuple], at: int) -> int:
    """The index just past the ) that closes the ( at tokens[at]."""
    depth = 0
    for index in range(at, len(tokens)):
        depth += 1 if _is(tokens, index, "(") else -1 if _is(tokens, index, ")") else 0
        if depth == 0:
            return index + 1
    return len(tokens)


def _from_list(tokens: List[tuple], at: int, join: bool) -> List[str]:
    """The tables of a FROM list (or the one table of a JOIN) starting at tokens[at]."""
    found = []
    while at < len(tokens):
        while _up(tokens, at) in ("ONLY", "LATERAL"):
            at += 1
        if _is(tokens, at, "("):  # a subquery or a nested join: the walk reads its own FROM
            at = _closing(tokens, at)
        elif _up(tokens, at) not in _CLAUSE:
            name, after = _name(tokens, at)
            if not name:
                break
            at = after
            if _is(tokens, at, "("):  # a function: a table only when it names a schema
                at = _closing(tokens, at)
                if "." in name:
                    found.append(name)
            else:
                found.append(name)
                if _is(tokens, at, "*"):
                    at += 1
        else:
            break
        if _up(tokens, at) == "TABLESAMPLE":
            at += 2
            if _is(tokens, at, "("):
                at = _closing(tokens, at)
            if _up(tokens, at) == "REPEATABLE":
                at = _closing(tokens, at + 1)
        if _up(tokens, at) == "AS":
            at += 1
        if at < len(tokens) and tokens[at][0] in ("word", "quoted") and _up(tokens, at) not in _CLAUSE:
            at += 1  # an alias
            if _is(tokens, at, "("):
                at = _closing(tokens, at)  # its column names
        if join or not _is(tokens, at, ","):
            break
        at += 1
    return found


def _denied(tokens: List[tuple], at: int, body: bool) -> bool:
    """A statement starting at tokens[at] that acts beyond the schema without naming a table: COPY, SET ROLE,
    ALTER ROLE, ALTER SYSTEM, CREATE EXTENSION and the like. CREATE SCHEMA and FOREIGN TABLE are for the top level."""
    upper, following = _up(tokens, at), _up(tokens, at + 1)
    if upper == "CREATE" and following == "OR":  # OR REPLACE
        following = _up(tokens, at + 3)
    return (upper in _BODY_DENIED or (upper == "ALTER" and following in _ALTER_DENIED)
            or (upper == "CREATE" and following in _CREATE_DENIED and (body or following not in ("SCHEMA", "FOREIGN"))))


def _starts(tokens: List[tuple], at: int) -> bool:
    """Whether a statement can start at tokens[at]. ATOMIC is a name like any other unless it follows BEGIN."""
    previous = _up(tokens, at - 1)
    return (at == 0 or _is(tokens, at - 1, ";")
            or previous in _STARTS and (previous != "ATOMIC" or _up(tokens, at - 2) == "BEGIN"))


def _updates(tokens: List[tuple], at: int, start: int) -> bool:
    """Whether the UPDATE at tokens[at], in the statement that starts at tokens[start], is a statement itself: not
    an upsert's, a trigger's event, a lock or a column."""
    if _up(tokens, at + 1) == "SET":  # ON CONFLICT DO UPDATE SET, or MERGE's: of a table named already
        return False
    if _is(tokens, at - 1, "("):  # after AS a CTE, but in CREATE TYPE a column
        typed = _up(tokens, start) == "CREATE" and _up(tokens, start + 1) == "TYPE"
        return _up(tokens, at - 2) in _INNER_STARTS | {"AS", "MATERIALIZED"} and not typed
    if _up(tokens, at - 1) == "AS":  # the first AS of a PREPARE; else an alias
        return _up(tokens, start) == "PREPARE" and all(_up(tokens, i) != "AS" for i in range(start, at - 1))
    label = _is(tokens, at - 1, ">") and _is(tokens, at - 2, ">")  # <<name>>; one > is a comparison
    return (_starts(tokens, at) or label or _up(tokens, at - 1) in _UPDATE_AFTER
            or _is(tokens, at - 1, ")"))  # ) ends a CTE


def _references(tokens: List[tuple], body: bool = False):
    """Every name a statement's tokens point at, and the schemas it names with SCHEMA. SQL in a function body
    (a string or $tag$ body after AS or DO) or in an EXECUTE string is read too. A statement that acts beyond
    the schema without naming a table counts as an empty name, which no schema vouches for."""
    names, schemas, opened, joined, listing = [], [], [""], [False], [False]
    start = skipped = 0  # where the current statement starts; the index before which all is read already
    for at, (kind, value) in enumerate(tokens):
        if at < skipped:
            continue
        upper = _up(tokens, at)
        previous = _up(tokens, at - 1) if at else ""
        if _starts(tokens, at):
            start = at
            if (body or at == 0) and _denied(tokens, at, body):  # at the top level THEN and ELSE are a CASE's
                names.append("")
        # in a body, as outside() refuses them at the top level: an escape may have hidden the word until now
        if body and upper in _DROPS and not (upper == "DELETE" and previous == "ON"):
            names.append("")
        if value.strip('"').lower() == "set_config" and _is(tokens, at + 1, "(") and not _is(tokens, at - 1, "."):
            names.append("")  # it does what SET does, and what it sets may be a variable
        executed = previous == "EXECUTE" or (_is(tokens, at - 1, "(") and _up(tokens, at - 2) == "EXECUTE")
        done = previous == "DO" or (_up(tokens, at - 2) == "LANGUAGE" and _up(tokens, at - 3) == "DO")
        if kind in ("string", "body") and (previous == "AS" or executed or done):
            inner, inner_schemas = _references(_lex(value), True)
            names += inner
            schemas += inner_schemas
        elif _is(tokens, at, "("):
            opened.append(tokens[at - 1][1].lower() if at and tokens[at - 1][0] == "word" else "")
            joined.append(False)
            listing.append(False)
        elif _is(tokens, at, ")") and len(opened) > 1:
            opened.pop()
            joined.pop()
            listing.pop()
        elif _is(tokens, at, ";") or upper in ("BEGIN", "LOOP"):  # a new statement in a body: no FROM list
            # or JOIN carries past it (THEN and ELSE also end CASE branches inside a FROM list, so not those)
            joined[-1] = listing[-1] = False
        elif _is(tokens, at, ",") and listing[-1]:  # the next item of a FROM list, after a join or not
            names += _from_list(tokens, at + 1, True)
        elif upper in _FROM_ENDS:
            listing[-1] = False
        elif upper == "OPERATOR" and at == start + 1 and _up(tokens, start) == "CREATE":
            name, options = _operator(tokens, at + 1)
            found, skipped = _operator_options(tokens, options)
            names += [name] + found
        elif (upper in _TARGET_WORDS or upper == "SCHEMA" or (upper == "OF" and previous == "PARTITION")
              or (upper in _OBJECT_KINDS and previous in ("CREATE", "REPLACE", "ALTER"))
              or (upper == "CONVERSION" and previous == "DEFAULT") or (upper == "INDEX" and previous == "ALTER")):
            after = at + 1
            if _up(tokens, after) == "IF":
                after += 3 if _up(tokens, after + 1) == "NOT" else 2
            name, _ = _name(tokens, after)
            if name:
                (schemas if upper == "SCHEMA" else names).append(name)
        elif upper == "UPDATE" and _updates(tokens, at, start):
            name, _ = _name(tokens, at + 2 if _up(tokens, at + 1) == "ONLY" else at + 1)
            if name:
                names.append(name)
        elif upper in ("FROM", "JOIN") and previous != "DISTINCT" and opened[-1] not in _NOT_TABLE:
            joined[-1] = upper == "JOIN"
            listing[-1] = True
            names += _from_list(tokens, at + 1, True)
        elif upper == "USING" and _up(tokens, start) == "MERGE":  # its other table, whose ON is a condition
            joined[-1] = True
            names += _from_list(tokens, at + 1, True)
        elif upper == "ON" and _up(tokens, start) == "COMMENT" and at == start + 1:
            commented = _up(tokens, at + 1)
            if commented == "OPERATOR":
                names.append(_operator(tokens, at + 2)[0])
            elif commented in _COMMENTED:
                names.append(_name(tokens, at + 2)[0] or "")
            elif commented not in _COMMENTED_ON | _TARGET_WORDS | {"SCHEMA", "MATERIALIZED"}:
                names.append("")  # a role, a database, an extension
        elif upper == "ON" and _up(tokens, start) == "CREATE" and _up(tokens, start + 1) == "STATISTICS":
            pass  # its columns; the table follows FROM
        elif upper == "ON" and not joined[-1]:  # after a JOIN at this level, ON is the join's condition
            if _up(tokens, at + 1) in _RULE_EVENTS and _up(tokens, at + 2) == "TO":
                name, _ = _name(tokens, at + 3)
            elif _up(tokens, at + 1) in _ON_SKIP:
                name = None
            else:
                name, _ = _name(tokens, at + 2 if _up(tokens, at + 1) in ("TABLE", "COLUMN") else at + 1)
            if name:
                names.append(name)
        elif upper == "INHERITS" and _is(tokens, at + 1, "("):  # every parent table in the list
            inside, end = at + 2, _closing(tokens, at + 1) - 1
            while inside < end:
                name, after = _name(tokens, inside)
                if name:
                    names.append(name)
                inside = after if name else inside + 1
        elif kind in ("word", "quoted") and not _is(tokens, at - 1, "."):  # a function anywhere: a schema's code
            name, after = _name(tokens, at)
            if name and "." in name and _is(tokens, after, "("):
                names.append(name)
    return names, schemas


def outside(text: str, schema: str) -> List[str]:
    """The statements of a migration that reach outside schema, or that it cannot vouch for: a name not
    qualified with the schema, a DROP, TRUNCATE, DELETE, GRANT, set_config or search_path change, or any
    statement other than CREATE, ALTER TABLE, COMMENT ON, INSERT INTO and UPDATE. A plugin's tests assert this
    is []. SQL a function puts together as it runs (format(), ||) cannot be read here."""
    found = []
    quoted = '"%s"' % schema
    for statement in statements(text):
        if (not _KINDS.match(statement)
                or re.search(r"(?i)\b(DROP|TRUNCATE|(?<!ON )DELETE|GRANT|REVOKE|search_path)\b", statement)):
            found.append(statement)
            continue
        # the schema itself only where SCHEMA names it: anywhere else a bare name goes through search_path
        names, schemas = _references(_lex(statement))
        if (not (names or schemas) or any(name not in (schema, quoted) for name in schemas)
                or any(not name.startswith((schema + ".", quoted + ".")) for name in names)):
            found.append(statement)
    return found


def _lock(schema: str) -> int:
    """A pg_advisory_xact_lock key of the schema's own, so two setups never migrate one schema at once."""
    return int.from_bytes(hashlib.sha256(("pgmigrate:" + schema).encode()).digest()[:8], "big", signed=True)


def apply(connection, schema: str, folder: Path) -> List[str]:
    """Apply what is missing in one transaction per run; the names of the files applied."""
    schema = schema_name(schema)
    files = migrations(folder)
    applied: List[str] = []
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (_lock(schema),))
        ident = '"%s"' % schema  # quoted: a reserved word (user, order) is a name a plugin may use
        connection.execute("CREATE SCHEMA IF NOT EXISTS %s" % ident)
        connection.execute("CREATE TABLE IF NOT EXISTS %s.schema_migrations (version text PRIMARY KEY, "
                           "name text NOT NULL, checksum text NOT NULL, "
                           "applied_at timestamptz NOT NULL DEFAULT now())" % ident)
        done = dict(connection.execute("SELECT version, checksum FROM %s.schema_migrations" % ident).fetchall())
        for version, name, checksum, text in files:
            if version in done:
                if done[version] != checksum:
                    raise Refused("migration %s changed after it was applied: put the change in a new numbered "
                                  "file instead" % name)
                continue
            connection.execute(text)  # whole: with no parameters psycopg sends it as one simple query
            connection.execute("INSERT INTO %s.schema_migrations (version, name, checksum) VALUES (%%s, %%s, %%s)"
                               % ident, (version, name, checksum))
            applied.append(name)
    return applied


def run(schema: str, folder: Path, env: Mapping[str, str] = os.environ, log=print) -> int:
    """Connect with the layer's string and apply; the exit status."""
    try:
        found = pgconfig.uri(env)
    except pgconfig.ConfigError as exc:
        log("Not done: %s" % exc)
        return 1
    if not found:
        log(NO_CONNECTION)
        return 1
    try:
        uri = pgconfig.connection(found, env)
    except pgconfig.ConfigError as exc:
        log("Not done: %s" % exc)
        return 1
    pgconfig.add_driver_path(env)
    try:
        import psycopg
    except ImportError:
        log(NO_DRIVER)
        return 1
    try:
        with psycopg.connect(uri, connect_timeout=10, autocommit=True) as connection:
            done = apply(connection, schema, folder)
    except Refused as exc:
        log("Not done: %s" % exc)
        return 1
    except psycopg.Error as exc:
        first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        log("Not done: %s" % pgconfig.redact(first, uri))
        return 1
    log("%s: applied %s." % (schema, ", ".join(done)) if done else "%s: up to date." % schema)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--schema", required=True, help="the plugin's own Postgres schema")
    parser.add_argument("--migrations", required=True, type=Path, help="the folder of NNNN_<what>.sql files")
    args = parser.parse_args(argv)
    return run(args.schema, args.migrations)


if __name__ == "__main__":
    raise SystemExit(main())
