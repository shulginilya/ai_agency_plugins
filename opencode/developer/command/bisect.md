---
description: Find the commit that introduced a regression by bisecting a scripted reproduction, then read the culprit.
model: claude-opus-5-5
---

Find what broke: $ARGUMENTS

Follow the `regression-triage` skill.

1. Reduce the failure to one verdict command that exits 0 when good and
   non-zero when bad, and check it is deterministic on the current (bad) code:

   ```bash
   python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/regression-triage/scripts/git_bisect.py" --check --cmd "<verdict>" --times 5
   ```

   You want exit 1 (it fails every time), and the output it shows must be this bug: a mistyped command
   fails every time too. Exit 3 is a flaky verdict, exit 0 one that does not show the failure, and
   exit 2 a command that did not run. Fix the verdict first.

2. Bracket the range. If the user did not give a good ref, propose one from
   `git log --oneline --first-parent -30` or `git tag --sort=-creatordate` and
   confirm it before bisecting. Check out the good ref in a separate worktree
   (`git worktree add --detach <temp folder> <ref>`, with the dependencies installed), and run the
   same `--check` with `--cwd <temp folder>`: it must exit 0. Then `git worktree remove` it.
3. Print the plan first and read its warnings — a dirty tree, a lockfile change
   in range, a shallow clone or many merges each change the invocation:

   ```bash
   python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/regression-triage/scripts/git_bisect.py" --good <ref> --cmd "<verdict>"
   ```

4. Then run it, adding `--setup` when dependencies changed in the range and
   `--times` when the verdict is not perfectly stable:

   ```bash
   python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/regression-triage/scripts/git_bisect.py" --good <ref> --cmd "<verdict>" --run
   ```

5. Read the culprit commit and the file's history, then report in the skill's
   format with a fix direction of revert or forward-fix:

   ```bash
   python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/regression-triage/scripts/history.py" <file> --lines <range>
   ```

If bisection is not possible — no repro, squashed or shallow history, a flaky
verdict — say so, fall back to history and blame, and label the culprit as
inferred rather than bisected.
