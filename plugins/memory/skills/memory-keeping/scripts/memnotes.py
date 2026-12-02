"""Read the notes agents keep in markdown files, such as Claude Code's memory folder, as memories to import.

The files are only ever opened to read. Nothing here writes, and a memory's id comes from where it was found,
so reading the same folder again names the same memories.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import memimport
import records

FILE_MAX = 1024 * 1024  # bytes; a notes file is short, and reading far more could exhaust this machine
FILES_MAX = 500
INDEX = "MEMORY.md"  # Claude Code's list of its own files: it holds no fact of its own
TAG = "imported"
# Claude Code's own kinds of memory, and what each becomes here
TYPES = {"feedback": "feedback", "user": "preference", "reference": "reference", "project": "fact"}
HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$")
FENCE = re.compile(r"^[ \t]*(```|~~~)")

Skipped = Tuple[str, str]  # what was left out, and why


def slug(directory: Path) -> str:
    """How Claude Code names a project's folder: every character that is not a letter or digit becomes "-"."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(directory))


def default_folder(directory: Path, env: Mapping[str, str] = os.environ) -> Path:
    home = env.get("CLAUDE_CONFIG_DIR")
    base = Path(home) if home else Path(env.get("HOME") or env.get("USERPROFILE") or os.path.expanduser("~")) / ".claude"
    return base / "projects" / slug(directory) / "memory"


def _split_header(text: str) -> Optional[Tuple[Dict[str, str], str]]:
    """The header of a file that starts with one, and what follows it; None for a file without a header."""
    lines = text.lstrip("﻿").split("\n")
    if lines[0].rstrip() != "---":
        return None
    for end in range(1, len(lines)):
        if lines[end].rstrip() == "---":
            found: Dict[str, str] = {}
            for line in lines[1:end]:
                key, _, value = line.strip().partition(":")
                if key in ("name", "description", "type") and value.strip():
                    found[key] = value.strip().strip("\"'").strip()
            return found, "\n".join(lines[end + 1:]).strip()
    return None


def _sections(text: str, stem: str) -> List[Tuple[str, str]]:
    """(title, body) per heading of a file without a header; what comes before the first heading takes the file's name."""
    found: List[Tuple[str, List[str]]] = [(stem, [])]
    fenced = False
    for line in text.lstrip("﻿").split("\n"):
        if FENCE.match(line):
            fenced = not fenced
        heading = None if fenced else HEADING.match(line)
        if heading:
            found.append((heading.group(1), []))
        else:
            found[-1][1].append(line)
    return [(title, "\n".join(lines).strip()) for title, lines in found if "\n".join(lines).strip()]


def _id(project: str, name: str, title: str, seen: Dict[Tuple[str, str], int]) -> str:
    key = (name, title)
    seen[key] = seen.get(key, 0) + 1
    # the heading, not its place: a section added above it must not make it a new memory
    raw = "\0".join(("memnotes", project, name, title, str(seen[key])))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _doc(project: str, name: str, title: str, body: str, kind: str, seen: Dict[Tuple[str, str], int]) -> Dict[str, Any]:
    doc = records.build(project, records.clean_line(title)[:records.TITLE_MAX], body, kind, tags=[TAG])
    doc["_id"] = _id(project, name, title, seen)
    return doc


def _text(path: Path) -> Tuple[Optional[bytes], Optional[str]]:
    """The file's bytes, or why it cannot be used."""
    try:
        if path.is_symlink():
            return None, "a link, which is not followed"
        if not path.is_file():
            return None, "not a file"
        with path.open("rb") as stream:
            data = stream.read(FILE_MAX + 1)
    except OSError as exc:
        return None, "cannot read it: %s" % (exc.strerror or exc)
    if len(data) > FILE_MAX:
        return None, "larger than %d MB" % (FILE_MAX // (1024 * 1024))
    return data, None


def read(folder: Path, project: str) -> Tuple[List[Dict[str, Any]], List[Skipped], str]:
    """The memories the folder's markdown files hold, what was left out and why, and a code naming the files read.

    Subfolders and links are not followed, and a file or section that cannot be saved is left out on its own.
    """
    try:
        names = sorted(os.listdir(str(folder)))
    except OSError as exc:
        raise memimport.ImportRefused(folder, "cannot read the folder: %s" % (exc.strerror or exc))
    if len(names) > FILES_MAX:
        raise memimport.ImportRefused(folder, "it holds more than %d files" % FILES_MAX)
    docs: List[Dict[str, Any]] = []
    skipped: List[Skipped] = []
    digest = hashlib.sha256()
    seen: Dict[Tuple[str, str], int] = {}
    for name in names:
        label = records.clean_line(name)
        path = folder / name
        if name == INDEX:
            skipped.append((label, "the index of the files, not a memory"))
            continue
        if not name.lower().endswith(".md"):
            skipped.append((label, "not a markdown file"))
            continue
        data, why = _text(path)
        if data is None:
            skipped.append((label, why or "cannot be used"))
            continue
        digest.update(hashlib.sha256(name.encode("utf-8", "surrogateescape")).digest() + hashlib.sha256(data).digest())
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append((label, "not text"))
            continue
        header = _split_header(text)
        if header:
            head, body = header
            title = head.get("description") or head.get("name") or path.stem
            wanted = [(title, body, TYPES.get(head.get("type", ""), "fact"))] if body else []
        else:
            wanted = [(title, body, "fact") for title, body in _sections(text, path.stem)]
        if not wanted:
            skipped.append((label, "nothing in it"))
        for number, (title, body, kind) in enumerate(wanted, 1):
            where = label if len(wanted) == 1 else "%s, section %d" % (label, number)
            try:
                docs.append(_doc(project, name, title, body, kind, seen))
            except records.SecretFound:
                skipped.append((where, "it looks like it holds a secret"))
            except records.RecordError as exc:
                skipped.append((where, "cannot be saved: %s" % exc))
    return docs, skipped, digest.hexdigest()
