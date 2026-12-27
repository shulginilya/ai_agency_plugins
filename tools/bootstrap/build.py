#!/usr/bin/env python3
"""Write the embedded scripts into install_from_db.py, or --check that they are current.

    python tools/bootstrap/build.py            # rewrite the embedded section
    python tools/bootstrap/build.py --check    # exit 1, naming the stale files, when it is out of date

The bootstrap carries exact copies of the shared skills' scripts it runs, so a change to any of them needs this
run again; the plugin-maintainer tests fail until it is.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List

ROOT = Path(__file__).resolve().parents[2]
SHARED = ROOT / "plugins" / "_shared" / "skills"
TARGET = Path(__file__).resolve().parent / "install_from_db.py"
START = "# --- embedded: written by tools/bootstrap/build.py, do not edit by hand ---\n"
END = "# --- end embedded ---\n"
FILES = {  # embedded path, as in a built plugin: the source in the shared skills
    "skills/postgres-layer/scripts/pgconfig.py": "postgres-layer/scripts/pgconfig.py",
    "skills/postgres-layer/scripts/pg_setup.py": "postgres-layer/scripts/pg_setup.py",
    "skills/postgres-layer/scripts/requirements.txt": "postgres-layer/scripts/requirements.txt",
    "skills/project-env/scripts/envfile.py": "project-env/scripts/envfile.py",
    "skills/plugin-freshness/scripts/dbinstall.py": "plugin-freshness/scripts/dbinstall.py",
}


def embedded() -> Dict[str, str]:
    return {path: (SHARED / source).read_text(encoding="utf-8").replace("\r\n", "\n")
            for path, source in sorted(FILES.items())}


def section(files: Dict[str, str]) -> str:
    return START + "EMBEDDED: Dict[str, str] = " + json.dumps(files, indent=1, sort_keys=True) + "\n" + END


def current(text: str) -> str:
    if text.count(START) != 1 or text.count(END) != 1 or text.index(START) > text.index(END):
        raise SystemExit("%s has no single embedded section between its markers" % TARGET)
    return text[text.index(START):text.index(END) + len(END)]


def stale(text: str) -> List[str]:
    """The embedded paths whose copy differs from its source, or is missing or extra."""
    body = current(text)[len(START):-len(END)].split("=", 1)[1]
    have = json.loads(body)
    want = embedded()
    return sorted(path for path in set(have) | set(want) if have.get(path) != want.get(path))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="only say whether the embedded section is current")
    args = parser.parse_args(argv)
    text = TARGET.read_text(encoding="utf-8").replace("\r\n", "\n")
    if args.check:
        changed = stale(text)
        if changed:
            print("%s is out of date: %s. Run python tools/bootstrap/build.py." % (
                TARGET.relative_to(ROOT).as_posix(), ", ".join(changed)))
            return 1
        print("%s is current." % TARGET.relative_to(ROOT).as_posix())
        return 0
    new = text.replace(current(text), section(embedded()))
    if new != text:
        TARGET.write_bytes(new.encode("utf-8"))  # \n kept as written: write_text takes newline= only from 3.10
        print("Wrote %s." % TARGET.relative_to(ROOT).as_posix())
    else:
        print("%s is current." % TARGET.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main())
