---
description: Diagnose a bug in a Node.js, TypeScript, React, Next.js, Vercel or eve codebase down to its root cause — read the stack, reproduce, match the stack's bug classes, prove the mechanism — without changing code.
model: claude-opus-5-5
---

Diagnose: $ARGUMENTS

If that is empty, ask for the symptom first: what happens, what should happen,
where (which runtime, route, component or test) and since when.

Follow the `typescript-debugging` skill, steps 1 to 5. Change no file in the
repository in this command: the deliverable is a proved cause, not a patch.
Scratch scripts and probes go in a folder outside the repository (the system
temp folder), and are deleted before you report.

1. **Read the stack:** `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-development/scripts/stack.py`
   (`--dir <package>` for one package of a workspace). Exit 2: say there is no
   Node.js project there and stop.
2. **State the symptom** in the skill's four parts. If it used to work, say to
   bisect first and stop.
3. **Reproduce** with the test command `stack.py` printed, narrowed to the
   failing test:
   `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-debugging/scripts/repro.py --cmd "<command>" --times 10`.
   With no test that shows it, reproduce with a scratch script outside the
   repository. Exit 3 is intermittent: say so and look at shared state, order
   and timing first. Exit 4: a run hangs; that is the symptom to narrow. Exit 2:
   the command couldn't run; fix it. Exit 0: you don't have a reproduction yet;
   say what you tried.
4. **Narrow** with `/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/typescript-developer/skills/typescript-debugging/references/bug-classes.md`:
   the area and the row whose symptom matches, its first probe, a prediction
   stated before each probe, and a second explanation before testing the first.
5. **Prove** causation both ways, with inputs, state or configuration: fail on
   demand, stop when only that mechanism is removed. When stopping it needs a
   code change, that is the fix's two-way proof: report a Leading hypothesis
   and name it as the Next probe.
6. **Report** in the skill's format: Root cause, Trigger, Evidence, Blast
   radius, Fix, Guard. If it isn't proved, report a Leading hypothesis and its
   Next probe instead. Delete your scratch files first.

Never commit, push, open a pull request, create or edit a ticket, or move a
board card here.
