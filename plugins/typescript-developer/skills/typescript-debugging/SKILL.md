---
name: typescript-debugging
description: Diagnoses and fixes bugs in Node.js, TypeScript, React, Next.js, Vercel and eve codebases at their root cause. Reads the stack first, reproduces with the repo's own test command (and says whether it fails every time or only sometimes), matches the symptom against a table of the mechanisms these stacks actually produce (unhandled rejections, hydration mismatches, stale caches, cold-start state, missing awaits, wrong runtime), proves causation both ways, then fixes it test-first and sweeps for the same mechanism elsewhere. Use when asked to debug, diagnose or fix a bug, a crash, a stack trace, a failing or flaky test, a hydration error, a type error that "can't happen", or wrong output in a Node.js service, a TypeScript library, a React or Next.js app, a Vercel deployment or an eve agent.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# TypeScript debugging

A bug report is a symptom. Find the mechanism that produces it, prove that
mechanism is the one at work, and remove it. In a TypeScript stack the
strongest temptation is to make the error go away (`as any`, `?.`, an empty
`catch`, `suppressHydrationWarning`) instead of finding why the value is wrong.
Resist it.

```bash
python ../typescript-development/scripts/stack.py          # stack, versions, the test command
python scripts/repro.py --cmd "<test command> <the failing test>" --times 10
python scripts/suppression.py src/cart.ts                  # does the fix hide the symptom?
```

## 1. Read the stack

Run `stack.py` from the `typescript-development` skill in the failing
package (`--dir` for one package of a workspace). Note the Node.js, TypeScript,
React, Next.js and eve versions: many bugs here are "this API changed in the
version you're on". Install first if it says so, with the manager it names.

## 2. State the symptom

In four parts, before reading code:

- **Observed:** the exact error text, the wrong value, where it appears
  (server log, browser console, test output, a Vercel function log).
- **Expected:** what should happen, and where that comes from.
- **Scope:** which runtime (Node.js, the browser, the Edge runtime, a Vercel
  function, an eve sandbox), which route or component, which input.
- **Onset:** always, since a deploy, since a dependency or framework upgrade,
  only sometimes.

"It used to work" means the history is faster than the code: bisect first
(`git bisect` between a good and a bad commit).

## 3. Reproduce

Turn the symptom into one command: the test command `stack.py` printed,
narrowed to one test (`vitest run <file> -t "<name>"`, `jest -t "<name>"`,
`node --test --test-name-pattern "<name>"`). If no test shows it, reproduce
it with a scratch script in a folder outside the repository (the system temp
folder) that calls the public interface; the regression test in the repository
is written by the fix (step 6).

Then run it more than once:

```bash
python scripts/repro.py --cmd "pnpm vitest run src/cart.test.ts" --times 10
```

Exit 1 is a deterministic failure. Exit 3 is intermittent: look first at
shared module state, test order (`--sequence.shuffle`, `--runInBand`), timers
and dates, unawaited promises and network calls. Exit 4 means a run hung past
`--timeout` (it is killed with everything it started): a hang is its own
symptom, often an open handle, an unresolved promise or a missing timeout.
Exit 2 means the shell couldn't run the command: fix the command. Exit 0 means
the command doesn't reproduce it yet: you don't have a reproduction.

## 4. Narrow with the bug classes

Load `references/bug-classes.md` as soon as you have a reproduction. Find the
area (Node.js, TypeScript, React, Next.js, Vercel, eve) and the row whose
symptom matches, and run its first probe. Before each probe, write the
prediction: "if the cause is X, this value is already wrong here". Generate a
second explanation before you test the first.

Cuts that halve the search: the layer boundary (inspect the value where it
crosses from server to client, from route to service, from tool to model,
with a breakpoint under `node --inspect`, the browser's network tab, or a
scratch script outside the repository that calls that layer),
the runtime (does it fail under `node` but pass in the test runner's
environment?), the version (does it pass on the previous framework version?),
and the input (remove half of it).

## 5. Prove causation

Two tests, both needed:

1. **Make it fail on demand:** with the mechanism you claim, produce the
   failure from a clean state.
2. **Make it stop:** remove only that mechanism and the failure goes away;
   restore it and it comes back.

While diagnosing, change no file in the repository: prove both with inputs,
state and configuration (a crafted input, an environment variable, a forced
order). When the only way to make it stop is a code change, that proof is the
fix's two-way proof (step 6): report a leading hypothesis with that as the next
probe.

Without both you have a hypothesis. Report it as one. Where subagents are
available, test each competing hypothesis in its own fresh run.

## 6. Fix the cause, test-first

Follow the `test-driven-development` skill's bug-fix cycle:

1. The regression test first, failing on its assertion for the reported
   reason: `tdd.py check --cmd "<the test>" --expect red`. An import error or
   a type error in the test file is not a red.
2. The smallest change that removes the mechanism. No rename, refactor or
   cleanup travels with it.
3. The two-way proof: revert the fix and the test is red, reapply it and it is
   green.
4. Every check `stack.py` printed: typecheck, lint, test, build. The test
   runner strips types; only the typecheck proves the fix type-checks.

Then run `scripts/suppression.py` on every file you changed. These remove the
evidence, not the cause, and are rejected unless the Captain asks for a
stopgap and you label it one:

- `as any`, `as unknown as`, a non-null `!`, a widened type, `@ts-ignore`,
  `@ts-expect-error`, a disabled lint rule;
- an empty `catch`, `.catch(() => {})`, a `?.` or `?? {}` at the crash site
  instead of where the value went missing;
- `suppressHydrationWarning`, a `useEffect` added only to hide a hydration
  mismatch, `dynamic(..., { ssr: false })` to dodge one;
- a retry, a `setTimeout`, a longer test timeout, or `.skip` on the test that
  caught it.

## 7. Sweep

Search for the same mechanism elsewhere (the same API misuse, the same
missing `await`, the same cache tag) and list every other site. Fix them in
this change only when the ticket covers them; otherwise list them.

## Report

```
Root cause: <file>:<line>: <the mechanism, in one sentence>
Trigger:    <the inputs, state, runtime or timing that produce it>
Evidence:   <what proved it: the failing assertion, the log line, the commit>
Blast radius: <every other caller or path that reaches it>
Fix:        <the smallest change that removes the cause>
Guard:      <the test that fails without the fix>
Checks:     <each stack.py command: pass/fail>
```

When causation isn't proved, report `Leading hypothesis:` instead of
`Root cause:`, with a `Next probe:` line saying what would confirm or kill
it. When a probe can only be run by editing the code, don't edit: name it as
the `Next probe:`. Delete your scratch files before reporting.

Never commit, push, open a pull request, create or edit a ticket, or move a
board card from this skill: shipping is a separate step.
