---
name: typescript-refactoring
description: Restructures Node.js, TypeScript, React, Next.js and eve code without changing what it does. Pins today's behaviour with tests, finds every caller (imports, re-exports, dynamic imports, plain mentions) with a script, lets the compiler find what search can't, then applies one mechanical move at a time with the typecheck and tests green between moves, and reports any behaviour that changed. Use when asked to refactor, clean up, restructure, extract a component or hook, split a module, rename a symbol or file, move code between Server and Client Components, remove duplication, or make room for a feature in a TypeScript or JavaScript codebase.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# TypeScript refactoring

A refactor changes structure and nothing else. When observable behaviour
changes (a rendered element, an error message, a route, an export, a log line)
it is a feature or a fix, and it goes in its own change with its own tests.

```bash
python ../typescript-development/scripts/stack.py    # the typecheck, lint, test and build commands
python scripts/callers.py parseConfig                # who uses it, and how
python scripts/callers.py Cart --root apps/web --json
```

## 1. Name the reason

What the refactor makes possible or cheaper: "the new payment provider needs
this split", "this component renders three unrelated things". With no reason
beyond taste, stop: churn costs review time and conflicts.

## 2. Read the stack and get to green

Run `stack.py` from the `typescript-development` skill. Run every check it
prints: typecheck, lint, test, build. Don't refactor on red: a failing check
before you start means you can't tell your breakage from what was there.
Report it and stop, or fix it as its own change first.

## 3. Pin the behaviour

- Tests cover the code: run them and note what they don't cover.
- No tests: write **characterization** tests that assert what the code does
  today, through its public interface (what a component renders, what a
  route returns, what a function returns), including behaviour that looks
  wrong. Fixing it is a separate change.
- Snapshot tests count as a pin only when you read the snapshot.

## 4. Find every caller

Run `scripts/callers.py <symbol>`. It lists files that define, import,
re-export, dynamically import or mention the name, and skips `node_modules`
and build output. Then cover what search can't see:

- **the compiler:** after a rename or a signature change, the typecheck lists
  every typed caller it broke. It is the most complete caller list you have;
- names built at runtime: string keys, `import()` of a computed path, route segments,
  eve's file-path names, Next.js file conventions (`page.tsx`, `layout.tsx`,
  `route.ts`) that the framework imports by path;
- public exports of a published package, which have callers in other
  repositories: the change becomes an expand-contract migration.

## 5. One move at a time

Load `references/refactoring-moves.md` and take the move that fits. After each
move run the typecheck and the tests; on green, keep it (commit it if the
Captain asked for commits); on red, revert the move and take a smaller one.
Never debug forward from a red refactor.

Prefer the editor's or the compiler's rename and move over search-and-replace.
Don't mix a dependency upgrade, a formatter run or a lint-rule change into the
refactor.

## 6. Stop when the reason is met

The feature now fits: stop. If the diff has grown past the reason (forty files
to add one field), revert and find a narrower seam. If the new code no longer
maps step by step to the old, it's a rewrite: say so, because the tests are no
longer proof.

## Report

```
Refactor:   <what changed shape, one sentence>
Reason:     <what this makes possible or cheaper>
Behaviour:  unchanged: <the tests and checks that prove it, green before and after>
Call sites: <n> updated in <n> files; <any the search or compiler couldn't see>
Checks:     <each stack.py command: pass/fail>
Follow-up:  <anything left alone on purpose>
```

If any behaviour changed, even an error message or an ordering, say so under
its own heading.

Never commit unless asked, and never push, open a pull request, create or edit
a ticket, or move a board card from this skill.
