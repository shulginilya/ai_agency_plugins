#!/usr/bin/env python3
"""PostToolUse hook: report the suppressions an edit added to a TypeScript or JavaScript file.

Reads the hook event JSON on stdin, re-reads the file the tool touched, and
compares it with the same file at HEAD, or with its staged copy when HEAD
doesn't have it (a file moved with `git mv` and not committed yet). An
untracked file, or a repository with no commit yet, counts from empty. Only a pattern whose count grew is
reported, so a file that already had an `eslint-disable` stays quiet when an
unrelated line changes.

The patterns live in the typescript-debugging skill's `suppression.py`.

The report goes out as JSON `hookSpecificOutput.additionalContext`: for a
PostToolUse hook that is what reaches the model; plain stdout only shows in
the transcript.

It never blocks: the exit status is always 0, and an unreadable event, a
non-code file, a file outside a git repository or a git failure is ignored. A
hook that fails a valid edit is worse than no hook.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
# beside this plugin's skills once built, in _shared in the source
SKILL_SCRIPTS = next((d for d in (PLUGIN_ROOT / "skills" / "typescript-debugging" / "scripts",
                                  PLUGIN_ROOT.parent / "_shared" / "skills" / "typescript-debugging" / "scripts")
                      if (d / "suppression.py").is_file()),
                     PLUGIN_ROOT / "skills" / "typescript-debugging" / "scripts")
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

MAX_BYTES = 512_000

try:
    from suppression import added, is_code  # type: ignore
except ImportError:  # installed without the skill: stay silent
    added = None
    is_code = None


def target_path(event):
    tool_input = event.get("tool_input") or {}
    raw = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("filePath")
    return Path(str(raw)) if raw else None


def git(folder: Path, *args: str):
    try:
        return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None


def at_head(path: Path):
    """The file's text at HEAD, else its staged copy, "" when neither has it, None outside a git repository."""
    inside = git(path.parent, "rev-parse", "--is-inside-work-tree")
    if inside is None or inside.returncode != 0:
        return None
    for ref in ("HEAD:./", ":./"):
        shown = git(path.parent, "show", ref + path.name)
        if shown is not None and shown.returncode == 0:
            # read_text turns \r\n into \n; do the same here, or a CRLF file differs on every edit
            return shown.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return ""


def main() -> int:
    if added is None or is_code is None:
        return 0
    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(event, dict):
        return 0

    path = target_path(event)
    if path is None or not path.is_file() or not is_code(path):
        return 0
    try:
        if path.stat().st_size > MAX_BYTES:
            return 0
        after = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0

    before = at_head(path.resolve())
    if before is None:
        return 0
    hits = added(before, after)
    if hits:
        message = ("typescript-developer: this edit added to %s: %s. If this is the fix, check it removes "
                   "the cause rather than the evidence." % (path.name, "; ".join(hits)))
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
