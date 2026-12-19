---
description: Implement a feature or fix in a Node.js, TypeScript, React, Next.js, Vercel or eve codebase with the TypeScript Developer — read the stack, load its best practices, build test-first, verify with the repo's own checks, self-review.
model: claude-opus-5-5
---

Implement: $ARGUMENTS

First check the branch: run `git branch --show-current`, and find the default
branch with `git symbolic-ref --short refs/remotes/origin/HEAD`. It prints
`origin/main`: compare the name without the `origin/` prefix. With no
`origin/HEAD`, the default branch is `main`, else `master`. If you are on the
default branch, or in a detached HEAD (an empty current branch), say to create
a branch for this work first and stop: nothing is changed.

If the request is empty, run
`python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-development/scripts/stack.py` and ask
what to build, with the stack it printed as context.

Otherwise follow the `typescript-development` skill:

1. **Read the stack.** `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-development/scripts/stack.py`
   (with `--dir <package>` for one package of a workspace). Exit 2: say there is
   no Node.js project there and stop. Install first if it says so.
2. **Load the practices** on its `references:` line, and only those.
3. **Orient and plan.** Read the owning module, its closest equivalent and
   their tests. State the goal, slices, contracts and verification. Wait for
   agreement when the change alters a contract or adds a dependency; otherwise
   proceed.
4. **Build each slice test-first** with the `test-driven-development` skill,
   checking each step with
   `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/test-driven-development/scripts/tdd.py check --cmd "<scoped tests>" --expect red|green`.
   For a large change, give each slice to a `typescript-developer` subagent run
   with its acceptance criterion and the package folder, one at a time.
5. **Verify** with every check `stack.py` printed: typecheck, lint, test,
   build. Report failures you did not cause rather than fixing them here.
6. **Self-review** the diff against each loaded reference, then report in the
   skill's format.

Never commit, push, open a pull request, create or edit a ticket, or move a
board card here.
