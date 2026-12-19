---
description: Restructure Node.js, TypeScript, React, Next.js or eve code without changing behaviour — pin it with tests, find every caller, one compiler-checked move at a time.
model: claude-opus-5-5
---

Refactor: $ARGUMENTS

First check the branch: run `git branch --show-current`, and find the default
branch with `git symbolic-ref --short refs/remotes/origin/HEAD`. It prints
`origin/main`: compare the name without the `origin/` prefix. With no
`origin/HEAD`, the default branch is `main`, else `master`. If you are on the
default branch, or in a detached HEAD (an empty current branch), say to create
a branch for this work first and stop: nothing is changed.

If the request is empty, refactor what the conversation was last working on,
and say which target you picked before starting.

Follow the `typescript-refactoring` skill:

1. **Name the reason.** With no reason beyond taste, say so and stop.
2. **Read the stack and get to green:** `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-development/scripts/stack.py`
   (`--dir <package>` for one package), then every check it printed. On red
   before you start, report it and stop.
3. **Pin the behaviour** with the existing tests, or characterization tests
   where there are none.
4. **Find every caller:** `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-refactoring/scripts/callers.py <symbol>`,
   then what search can't see (runtime-built names, framework file
   conventions, published exports). The typecheck after the change is the
   complete list of typed callers.
5. **One move at a time** from `/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-refactoring/references/refactoring-moves.md`,
   with the typecheck and tests green between moves. On red, revert the move
   and take a smaller one.
6. **Report** in the skill's format, and say plainly whether any observable
   behaviour changed.

Never push, open a pull request, create or edit a ticket, or move a board card
here, and commit only when asked.
