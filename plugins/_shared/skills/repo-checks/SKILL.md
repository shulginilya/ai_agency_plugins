---
name: repo-checks
description: Finds the checks a repository declares (format, types, lint, tests, build) and runs them in order, stopping at the first failure, for Node.js, Python, Go, Rust and Makefile projects. Use when asked to verify a change, run the checks, tests, lint or type check, see whether the working tree is green, or find out which commands a repository uses to check itself.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# Run the repository's own checks

Verify a change the way the project verifies it. Never guess at a command: a
check counts only when the repository declares it.

```bash
python scripts/verify.py              # list the checks, fastest first
python scripts/verify.py --run        # run them, stop at the first failure
python scripts/verify.py --run --only test
python scripts/verify.py --root ../api --json
```

It reads `package.json` scripts, `pyproject.toml` tooling, Makefile targets,
`go.mod` and `Cargo.toml`, and takes the package manager from the lockfile.

| Exit | Meaning |
| --- | --- |
| 0 | The checks are listed, or they all passed |
| 1 | A check failed |
| 2 | The repository declares no checks. Say so; don't invent one |

## Reading a failure

- Report the first real error with its file and line, not the last line of output.
- Say whether the change caused it. Check the base commit; don't assume.
- Run the whole set before calling a change finished. A green test beside a
  broken type check is not green.
- Fix only what was asked for. Otherwise report and stop.
