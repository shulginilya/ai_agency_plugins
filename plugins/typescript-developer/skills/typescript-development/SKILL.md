---
name: typescript-development
description: Builds features and fixes in Node.js, TypeScript, React, Next.js, Vercel and eve codebases to their current best practices, test-first. Reads the project first (package manager, Node.js, TypeScript, React, Next.js and eve versions, Vercel config, and the repo's own typecheck, lint, test and build commands), loads only the practice checklists that apply, builds in red-green-refactor slices, verifies with the repo's checks, and self-reviews against the checklists before handing off. Use when asked to implement, build, add or fix something in a Node.js service, a TypeScript library, a React or Next.js app, a Vercel deployment or an eve agent, or to work a ticket in such a repo.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# TypeScript development

Build the change the way a senior Node.js, TypeScript, React, Next.js,
Vercel and eve engineer
would: read the project before writing, follow its conventions, prove each
behaviour with a test that failed first, and leave the code passing the
repo's own checks and the practices in `references/`.

```bash
python scripts/stack.py            # what the project uses, its check commands, the references that apply
python scripts/stack.py --json     # the same facts as JSON
python scripts/stack.py --dir apps/web   # one package of a workspace
```

## 1. Read the stack

Run `scripts/stack.py` in the package you are changing (`--dir` for one
package of a workspace). It prints the package manager, the Node.js version
the repo declares, the TypeScript and React versions, the Next.js version and
router, what shows Vercel, the eve version and agent folders, or "not used"
for each, the
typecheck, lint, test and build commands, the install command when
`node_modules` is missing, and a `references:` line.

Exit 2 means there is no `package.json` there, or it can't be read: you are in
the wrong folder, or this is not a Node.js project. Say so and stop.

If it prints `install first`, run that command before anything else. Use only
the package manager it names: a second manager writes a second lockfile.

## 2. Load the practices that apply

Load only the references `stack.py` lists on its `references:` line, before
writing code:

- `references/node.md`: every Node.js project. Runtime, dependencies, async
  and errors, input and secrets, services in production, testing.
- `references/typescript.md`: when TypeScript is used. Compiler settings,
  types that tell the truth, modelling, generics, type tests.
- `references/react.md`: when React is used. Purity, state, effects, React 19
  actions and `use`, performance, accessibility, Testing Library.
- `references/nextjs.md`: when Next.js is used. Server and Client Components,
  data and caching, Server Actions and Route Handlers, routing files, assets,
  metadata and configuration.
- `references/vercel.md`: when the project deploys to Vercel. Functions on
  Fluid compute, configuration, environment and secrets, cron jobs,
  deployments.
- `references/eve.md`: when the project builds eve agents. Project files,
  instructions and skills, tools and approval, connections, subagents and
  sandbox, security, evals and deployment.

Load only the references for the areas `stack.py` reports. Don't load a
React checklist for an API, or the other way round.

Use the versions it reports. Use the APIs of the React, TypeScript, Next.js
and eve versions declared, and the built-ins of the declared Node.js version. When a practice
needs a newer version than the repo has, follow the repo and say so in the
report; never upgrade a runtime or a framework as a side effect.

## 3. Orient and plan

1. Find the module that owns the concern and its closest existing
   equivalent (a similar route, component, hook or service), and read both
   in full, with their tests. Match their patterns even where a reference
   would choose differently, unless the pattern is a defect: then name it.
2. State the plan in a few lines: the goal, the slices (each one a behaviour
   a user or caller can see), any contract that changes (an exported type, a
   route, a payload, a prop), and how each slice will be proved. A change to a
   contract or a dependency needs agreement before you build it.

## 4. Build each slice test-first

Follow the `test-driven-development` skill for every behaviour:

- **Red:** write one failing test for the next behaviour, through the public
  interface (an HTTP request, a function call, what a user sees in the
  component), and run it to see it fail on its assertion.
- **Green:** write the least code that passes it, following the loaded
  references.
- **Refactor:** on green only, then run the tests again.

Put the unhappy paths on the test list: invalid input, a failing or slow
dependency, empty and maximum sizes, and for React the loading, empty and
error states. A test you didn't see fail proves nothing.

## 5. Verify with the repo's checks

Run every command `stack.py` printed, in this order: typecheck, lint, test,
build. Run the whole set, not just your test file. Test runners strip types
without checking them, so a green test run says nothing about types; the
typecheck is its own step.

A red check you caused is yours to fix. A red check that was red before your
change (check on the base commit) is a finding to report, not to fix inside
this change.

## 6. Self-review against the references

Read your own diff (`git diff`) once against each loaded reference, item by
item, using each item's `Check:` line. Then:

- no `any`, `@ts-ignore`, `as unknown as`, or disabled lint rule added;
- no secret, debug log or commented-out code;
- no file changed outside the plan, no formatting churn, no dependency added
  without saying why;
- every new error branch and boundary has a test.

## 7. Report

```
Done:      <what now works, in a sentence>
Changed:   <path> — <what and why>, one line each
Cycles:    <test> — red: <how it failed> — green: <the change>
Verified:  <command> — <pass/fail, first real error if it failed>
Practices: <references loaded>; <any practice not followed, and why>
Not done:  <anything left or out of scope, or "nothing">
```

Never commit, push, open a pull request, create or edit a ticket, or move a
board card from this skill: shipping is a separate step.
