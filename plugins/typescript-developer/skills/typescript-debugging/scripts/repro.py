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
    2   nothing reproduced: bad usage (no command, --times below 1, a missing
        folder) or a command the shell could not run (not found, not executable)
    3   mixed results      (an intermittent reproduction)
    4   a run hung past --timeout: a hang, not a failing assertion

A run that times out is killed with everything it started (its whole process
group, or its process tree on Windows), so a hung test runner leaves no
processes behind.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
from pathlib import Path


# exit codes a shell uses for "command not found" or "not executable": sh's 126 and 127. cmd.exe
# exits 1 (9009 in a batch file) and says "is not recognized"; that text is only in English, so on
# another Windows locale an unknown command is reported as an ordinary failure
CANNOT_RUN = {9009} if os.name == "nt" else {126, 127}
NOT_RECOGNIZED = "is not recognized as an internal or external command"


def could_not_run(code, output: str) -> bool:
    if code in CANNOT_RUN:
        return True
    return os.name == "nt" and code == 1 and NOT_RECOGNIZED in output


def kill_tree(proc: "subprocess.Popen") -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=30)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        proc.kill()


def run_once(cmd: str, folder: Path, timeout: int):
    """(exit code, or None when it timed out; its output)."""
    if os.name == "nt":
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        group = {"start_new_session": True}
    proc = subprocess.Popen(cmd, shell=True, cwd=str(folder), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            **group)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out.decode("utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        try:
            proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        return None, "timed out after %ss" % timeout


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

    runs, passed, failed, timed_out, cannot_run, first_failure = 0, 0, 0, 0, False, None
    for run in range(1, args.times + 1):
        runs = run
        code, output = run_once(args.cmd, folder, args.timeout)
        if code == 0:
            passed += 1
            continue
        if first_failure is None:
            first_failure = {"run": run, "exit": code, "tail": output.strip().splitlines()[-15:]}
        if code is None:
            timed_out += 1
        elif could_not_run(code, output):
            cannot_run = True
            break
        else:
            failed += 1

    if cannot_run:
        verdict = "cannot run"
    elif timed_out:
        verdict = "hung"
    else:
        verdict = "pass" if failed == 0 else "fail" if passed == 0 else "intermittent"
    if args.json:
        print(json.dumps({"cmd": args.cmd, "runs": runs, "passed": passed, "failed": failed,
                          "timed_out": timed_out, "verdict": verdict, "first_failure": first_failure}, indent=2))
    else:
        meaning = {"pass": "passes every time: this command does not reproduce it",
                   "fail": "fails every time: a deterministic reproduction",
                   "intermittent": "intermittent: look for a race, shared state, time or test order",
                   "hung": "it hangs past --timeout: a hang is its own symptom, not a failing assertion",
                   "cannot run": "the shell could not run the command: check its spelling and that it is installed"}
        counts = "%d passed, %d failed" % (passed, failed)
        if timed_out:
            counts += ", %d timed out" % timed_out
        print("%d runs: %s: %s" % (runs, counts, meaning[verdict]))
        if first_failure:
            print("first failure (run %d, exit %s):" % (first_failure["run"], first_failure["exit"]))
            for line in first_failure["tail"]:
                print("  " + line)
    return {"pass": 0, "fail": 1, "intermittent": 3, "cannot run": 2, "hung": 4}[verdict]


if __name__ == "__main__":
    sys.exit(main())
