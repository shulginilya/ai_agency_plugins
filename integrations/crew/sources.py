"""Where the crew's generators find a plugin's commands: its own, and the shared ones it lists."""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

SHARED = "_shared"


def command_files(plugin: Path) -> List[Path]:
    """The command files a plugin ships, by name: commands/*.md, and plugins/_shared/commands/ for
    each name in its plugin.json's "shared_commands". The shared folder itself ships none."""
    if plugin.name == SHARED:
        return []
    try:
        listed = json.loads((plugin / "plugin.json").read_text(encoding="utf-8")).get("shared_commands") or []
    except (OSError, ValueError):
        listed = []
    shared = [plugin.parent / SHARED / "commands" / (name + ".md") for name in listed]
    return sorted([*(plugin / "commands").glob("*.md"), *(p for p in shared if p.is_file())], key=lambda p: p.stem)
