#!/usr/bin/env python3
"""Run a reproduction command several times and say whether it fails every time.

Usage:
    python scripts/repro.py --cmd "pnpm vitest run src/cart.test.ts" --times 10
    python scripts/repro.py --cmd "npm test -- -t 'order total'" --times 20 --dir apps/web
    python scripts/repro.py --cmd "..." --times 5 --json

Take the command from the test command `stack.py` printed, narrowed to the
failing test. A failure that shows 3 times in 10 is a different class of bug
(a race, shared state, time, order) from one that fails every time.

Exit codes:
    0   every run passed
    1   every run failed   (a deterministic reproduction)
    2   bad usage: no command, --times below 1, or a missing folder
    3   mixed results      (an intermittent reproduction)
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cmd", help="the reproduction command, run through the shell")
    parser.add_argument("--times", type=int, default=1, help="how many runs (default 1)")
    parser.add_argument("--dir", default=".", help="the folder to run it in (default: here)")
    parser.add_argument("--timeout", type=int, default=600, help="seconds per run (default 600)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    if not args.cmd:
        print("repro: give the command to run with --cmd", file=sys.stderr)
        return 2
    if args.times < 1:
        print("repro: --times must be 1 or more", file=sys.stderr)
        return 2
    folder = Path(args.dir)
    if not folder.is_dir():
        print("repro: no folder %s" % folder, file=sys.stderr)
        return 2

    passed, failed, first_failure = 0, 0, None
    for run in range(1, args.times + 1):
        try:
            result = subprocess.run(args.cmd, shell=True, cwd=str(folder), capture_output=True,
                                    text=True, errors="replace", timeout=args.timeout)
            code, output = result.returncode, (result.stdout + result.stderr)
        except subprocess.TimeoutExpired:
            code, output = None, "timed out after %ss" % args.timeout
        if code == 0:
            passed += 1
        else:
            failed += 1
            if first_failure is None:
                first_failure = {"run": run, "exit": code, "tail": output.strip().splitlines()[-15:]}

    verdict = "pass" if failed == 0 else "fail" if passed == 0 else "intermittent"
    if args.json:
        print(json.dumps({"cmd": args.cmd, "runs": args.times, "passed": passed, "failed": failed,
                          "verdict": verdict, "first_failure": first_failure}, indent=2))
    else:
        meaning = {"pass": "passes every time: this command does not reproduce it",
                   "fail": "fails every time: a deterministic reproduction",
                   "intermittent": "intermittent: look for a race, shared state, time or test order"}
        print("%d runs: %d passed, %d failed: %s" % (args.times, passed, failed, meaning[verdict]))
        if first_failure:
            print("first failure (run %d, exit %s):" % (first_failure["run"], first_failure["exit"]))
            for line in first_failure["tail"]:
                print("  " + line)
    return {"pass": 0, "fail": 1, "intermittent": 3}[verdict]


if __name__ == "__main__":
    sys.exit(main())
