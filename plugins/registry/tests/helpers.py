"""Shared test setup: the import path, and an environment that never touches HOME."""

from __future__ import annotations

import os
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
SKILL = PLUGIN / "skills" / "registry-keeping"
SCRIPTS = SKILL / "scripts"
SCHEMAS = SKILL / "schemas"
MIGRATIONS = SKILL / "migrations"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def isolated_env(root: Path, **extra) -> dict:
    """A copy of the environment whose config, data and home directories are under root."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_") and k != "CLAUDE_CONFIG_DIR"}
    env["XDG_CONFIG_HOME"] = str(root / "config")
    env["XDG_DATA_HOME"] = str(root / "data")
    env["HOME"] = str(root / "home")
    env["USERPROFILE"] = str(root / "home")
    env.update(extra)
    return env
