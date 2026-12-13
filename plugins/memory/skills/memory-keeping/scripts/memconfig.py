"""Memory's own files, and the agency's Postgres connection it borrows.

The connection string, the driver and the TLS settings come from the shared postgres-connection
skill (pgconfig), built into this plugin beside memory-keeping, so memory and every other plugin
that borrows it use one string and one driver. What stays here is memory's own: its pause mark and
the lock its setup holds, both beside the config file.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping


def _borrow():
    """pgconfig from the postgres-connection skill: beside this skill once built, in plugins/_shared in the
    repository."""
    skills = Path(__file__).resolve().parent.parent.parent
    for scripts in (skills / "postgres-connection" / "scripts",
                    skills.parent.parent / "_shared" / "skills" / "postgres-connection" / "scripts"):
        if (scripts / "pgconfig.py").is_file():
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            import pgconfig  # noqa: E402  (loaded by path: it ships in this plugin's postgres-connection skill)
            return pgconfig
    raise ImportError("postgres-connection/scripts/pgconfig.py is missing beside the memory-keeping skill")


pgconfig = _borrow()

ENV_URIS = pgconfig.ENV_URIS
ENV_URI = "AI_AGENCY_MEMORY_URI"  # memory's own name for it; AI_AGENCY_PG_URI wins over it
SCHEMES = pgconfig.SCHEMES
ConfigError = pgconfig.ConfigError
config_path = pgconfig.config_path
venv_dir = pgconfig.venv_dir
python_in = pgconfig.python_in
add_driver_path = pgconfig.add_driver_path
load = pgconfig.load
save = pgconfig.save
uri = pgconfig.uri
given = pgconfig.given
source = pgconfig.source
connection = pgconfig.connection
redact = pgconfig.redact


def paused_path(env: Mapping[str, str] = os.environ) -> Path:
    """The mark /memory:pause leaves beside the config file."""
    return pgconfig.config_dir(env) / "memory.paused"


def paused(env: Mapping[str, str] = os.environ) -> bool:
    """Paused by command, on this machine: no memory is read or written, and the database is left as it is."""
    return paused_path(env).exists()


def lock_path(env: Mapping[str, str] = os.environ) -> Path:
    """The file setup locks while it works, so two setups never write the config at once."""
    return pgconfig.config_dir(env) / "memory.lock"
