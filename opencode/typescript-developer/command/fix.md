---
description: Fix a bug in a Node.js, TypeScript, React, Next.js, Vercel or eve codebase whose root cause is proved — regression test first, the smallest change, a two-way proof, the repo's checks, no suppressions.
model: claude-opus-5-5
---

Fix: $ARGUMENTS

First check the branch: run `git branch --show-current`, and find the default
branch with `git symbolic-ref --short refs/remotes/origin/HEAD`. It prints
`origin/main`: compare the name without the `origin/` prefix. With no
`origin/HEAD`, the default branch is `main`, else `master`. If you are on the
default branch, or in a detached HEAD (an empty current branch), say to create
a branch for this work first and stop: nothing is changed.

Then state the cause you are fixing in one sentence and the evidence that
proved it. If neither this conversation nor the request holds one, there is no
proved cause: stop and run `/typescript-developer:diagnose` first.

Follow the `typescript-debugging` skill, steps 6 and 7.

1. **Read the stack:** `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-development/scripts/stack.py`
   (`--dir <package>` for one package). Install first if it says so.
2. **The regression test first,** through the public interface, failing for the
   reported reason on its assertion:
   `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/test-driven-development/scripts/tdd.py check --cmd "<the test>" --expect red`.
   An import or type error in the test is not a red.
3. **The smallest change** that removes the mechanism. No rename, refactor or
   cleanup travels with it.
4. **The two-way proof** with the same command: revert the fix and
   `--expect red` holds, reapply it and `--expect green` holds.
5. **Run every check `stack.py` printed:** typecheck, lint, test, build.
6. **No suppressions:** run
   `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-debugging/scripts/suppression.py <each changed file>`.
   Anything it finds that this fix added is a stopgap: remove it, or, if the
   Captain asked for a stopgap, label it one and name the real fix.
7. **Sweep** for the same mechanism elsewhere and list every other site.
8. **Report:** the cause, the change, the guard test, the checks with their
   results, the other sites.

Never commit, push, open a pull request, create or edit a ticket, or move a
board card here.
