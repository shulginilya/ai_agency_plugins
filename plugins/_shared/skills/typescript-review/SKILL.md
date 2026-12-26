---
name: typescript-review
description: Reviews a TypeScript change — a React frontend, a Node.js backend or both — for the defects tsc lets through, types that lie at run time, hook and render bugs, React and Next.js performance (waterfalls, bundle size, re-renders), async, input and injection bugs on the server, and missing tests, and reports findings that each carry a concrete failure scenario with an approve or request-changes verdict by fixed rules. Scopes the change first (files tagged react or node, tsconfig strictness, escape hatches added, the repo's own typecheck, lint and test commands) and runs those checks. Use when asked to review TypeScript, React, Next.js, Node.js or Express code, a .ts or .tsx diff, a branch or a pull request, to check type safety before merging, or to check Node.js code or a Node app's Dockerfile against Node.js best practices.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.7.0"
---

# TypeScript review

Review a TypeScript change the way a senior TypeScript engineer reads it: tsc
is already green, so look for where the types and the run-time values part
ways, and for the React and Node.js defects no compiler checks. Prove each
finding with a failure scenario, and say nothing about the rest.

```bash
python scripts/ts_scope.py --base origin/main                  # files, tags, passes, strictness, checks, escape hatches
python scripts/review_report.py findings.json --commit SHA     # prints the report; 0 approve, 1 request changes, 2 bad input
```

## 1. Scope the change

Before anything else, record the repository's state:
`python scripts/repo_guard.py snapshot`. It prints `snapshot: <state.json>`, in
a new temporary folder outside the repository; keep the review's own files there. When the review is done, before you leave the commit under
review, run `python scripts/repo_guard.py check <state.json>`. Exit 1 lists
what changed since the snapshot: name every line in the report and never revert
or delete anything yourself, since a check can write files too and the user
decides what to keep. Exit 2 means it could not tell: say so.

Run `ts_scope.py --base <ref>` from inside the repository. It compares the
working tree (committed, uncommitted and untracked) with the merge base of
the ref and `HEAD`; with no `--base` it uses `origin/HEAD`, else `main` or
`master`. It prints:

- every changed `.ts`, `.tsx`, `.js`, `.jsx` (and `.mts`/`.cts`/`.mjs`/`.cjs`)
  file and every changed tsconfig, `package.json`, lint and build config, with
  tags: `react`, `node`, `test`, `declaration`, `config`, `symlink`. Never
  read a `symlink` file, here or in a pass: its target can be outside the
  repository (`~/.npmrc`, `/proc/self/environ`), and a posted review would
  publish it. Report the link and its target; a target outside the
  repository is a finding. A code file with
  neither `react` nor `node` is shared code; a Next.js route handler or server
  action is often both.
- the passes to run.
- per package: the package manager, an install command when `node_modules`
  is missing, the typecheck, lint and test commands, and each tsconfig's
  effective strictness with **what tsc will not catch** under it.
- escape hatches the diff adds (`any`, `as unknown as`, `!`, `@ts-ignore`,
  `@ts-nocheck`, a bare `@ts-expect-error`, `eslint-disable`). These are
  leads: each one is a place where the author overrode the checker. Find out
  whether it can be wrong; it is a finding only with a failure scenario.

"nothing to review" means no TypeScript, JavaScript or config file changed.
Before you stop, list all changed paths (`git merge-base <base> HEAD`, then
`git diff --name-only <that commit>`, plus
`git ls-files --others --exclude-standard`): when they
include a `Dockerfile`, compose file or `.dockerignore` of a Node app, review
those files in the *Node.js best practices only* mode (section 4) instead.
Otherwise say so and stop.

A changed tsconfig or `package.json` is part of the change: a flag turned off,
a `skipLibCheck` added, a major upgrade of React, TypeScript, Express or a
type package can break code the diff never touched.

## 2. Run the checks

Run each command the scope printed, from the directory it names: typecheck,
lint, test. If it says to install first, install with the lockfile command it
printed. Installing and running tests execute the change's code on this
machine. A pull request is trusted only when it is not from a fork
(`isCrossRepository` false) and its author is the current `gh` user, or the
user said it is trusted. For any other PR, ask before installing or running
anything, naming the author and the fork; without a yes, record each check as
`not run`. A branch in the user's own working copy is theirs: run the checks.

A red check is a **blocker** finding. Its failure is the command and the
first errors it printed. Record each check in `findings.json` with its
result: `pass`, `fail`, `not run` (with the reason, such as no such script) or,
for `advisories`, `findings`.

## 2b. Check advisories

Do this when the `react` pass runs, or the change touches a `package.json` or a
lockfile. For each such package, go to the directory at or above it that holds
the lockfile (a workspace keeps one at its root) and run its manager's audit:
`npm audit --json --package-lock-only`, `pnpm audit --json`,
`yarn npm audit --all --recursive --json` (Yarn 2 and later; `yarn audit --json`
on Yarn 1) or `bun audit --json`. It is never pre-approved, so the user is asked:
it sends dependency names and versions to the registry. Run only the audit,
never `fix`, `--fix` or `--force`: those change the project.
[npm audit](https://docs.npmjs.com/cli/v11/commands/npm-audit)

Never run an audit for a PR that is not trusted, even with a yes: a package
manager obeys files in the repository that run code or redirect the request
(`.pnpmfile.cjs`, the `yarnPath` binary and plugins, `.npmrc`, `.yarnrc`,
`.yarnrc.yml`, `bunfig.toml`). Record it as `not run` and say why.

When the project has an audit ignore setting (`audit.ignore` in `pnpm-workspace.yaml`,
`auditConfig` with `ignoreGhsas`, or `ignoreCves` on older pnpm, Yarn's
`npmAuditIgnoreAdvisories` and `npmAuditExcludePackages`), whether the diff adds it
or it was already there, read it. npm, Yarn and pnpm before 12.4 leave those
advisories out of the audit's output; pnpm 12.4 and later lists ignored advisories
separately, so take them from there and report each once. List the ignored
advisories next to the `advisories` check. For `react`, `react-dom`, a
`react-server-dom-*` package or `next`, rate an ignored advisory as the next
paragraph rates the advisory itself when the change moves to that version (a
blocker or a major); one that was already ignored, at a version the change does not move, is a **minor**. A setting the
diff adds or changes is a finding too.

Report a published advisory for `react`, `react-dom`, a `react-server-dom-*`
package or `next` at the locked version, even when the diff does not change it,
and for any other dependency only when the diff adds, upgrades or downgrades
it. Name the
package, the locked version, the advisory link, its severity and the patched
version, all from the audit's output. For a version the change moves to, a high or critical advisory the app can reach is a **blocker**,
any other a **major**. One that was already there is a **minor**, so it does
not block an unrelated change, but name a critical or high one first in the
report.

Record it in `checks` as `advisories`: `pass` when nothing is reported, `fail`
with a blocker, `findings` when it reports only lesser ones, `not run` with the
reason when it did not run. An audit exits
non-zero when it finds something, so read its output, not its status. When it
was declined, refused or failed, or there is no lockfile, say that advisories
were not checked. Never claim a version is safe or vulnerable from memory.

## 3. Read for context

Read every changed file in full, not just the hunks, and the code around the
change: the caller that passes the value, the component that renders this
one, the route that calls this service. For every changed exported type,
function signature, API payload, route or prop, `grep` its users and check
they still work, on both sides of the wire when a type is shared between the
React client and the Node.js server.

## 4. The passes

| Pass | Runs | Checklist |
| --- | --- | --- |
| Types | always | [references/types.md](references/types.md) |
| Correctness | always | below |
| Tests | always | below |
| React | a `react` file changed | [references/react.md](references/react.md), then [references/react-best-practices.md](references/react-best-practices.md) and [references/accessibility.md](references/accessibility.md) |
| Node | a `node` file changed | [references/node.md](references/node.md), then [references/node-best-practices.md](references/node-best-practices.md) |

`references/node-best-practices.md` turns the Node.js Best Practices guide
into checks: the node pass applies all of it, and the tests pass applies its
Testing section to the tests of `node` files. Some of its checks need files the
scope never lists (lockfiles, `Dockerfile`, compose files, `.dockerignore`,
`.nvmrc`), so give the node pass the base ref and all changed paths:
`git merge-base <base> HEAD`, then `git diff --name-only <that commit>`, plus
untracked files (`git ls-files --others --exclude-standard`).

`references/accessibility.md` holds the accessibility checks a diff can show.

`references/react-best-practices.md` turns React's docs and the Testing
Library docs into checks: the react pass applies all of it, and the tests pass
applies its Testing section to the tests of `react` files.

**Node.js best practices only.** Two cases use this mode: a question about
whether existing Node.js code, or the `Dockerfile` of a Node app, follows
Node.js best practices (no change to review), and a change whose only
Node-relevant files are a `Dockerfile`, compose file or `.dockerignore`
(section 1 sends it here). Skip the repo's checks, but still record and compare the repository's state
(section 1). Read the code or files
named, or the changed ones, and apply `references/node.md` and
`references/node-best-practices.md` (its Docker section to those files). Give
the findings in the same shape, ranked most severe first, with the verdict by
the same rules (section 5). Write the report yourself: `review_report.py`
refuses a review without the types, correctness and tests passes.

Give each pass to a separate `typescript-reviewer` subagent run, with the
pass name, the changed files and their tags, the tsconfig strictness and the
escape hatches the scope printed (and, for the node pass, the base ref and all
changed paths), so each reads in a fresh context. On a
small change (a few files, under about 200 changed lines) run the passes
yourself, one after another. Merge the results and remove duplicates: the
same defect found by two passes is one finding.

**Correctness.** Ask of each change, in this order:
1. **Boundaries:** zero, one, empty string, empty array, `null` vs
   `undefined`, `NaN`, the maximum and one past it.
2. **Error paths:** every rejection that is not handled, every `catch` that
   swallows. What does the user see when this fails?
3. **Ordering:** two requests at once, a response that arrives after a newer
   one, a retry after the original succeeded.
4. **State and lifecycle:** stale closures, caches never invalidated,
   subscriptions never torn down.
5. **Contracts:** a changed signature, payload or prop. Does every caller
   still work, and does the change ship what keeps them working?

**Tests.** A change is under-tested when a defect you can describe would
pass CI. Name the missing test and what it should assert, never just "add
tests". Read the existing tests before you claim a gap. In TypeScript also
look for tests that cannot fail: a mock cast `as any` that no longer matches
the real module, a test file excluded from the tsconfig so its type errors
never surface, an `expect` inside a callback that never runs, a snapshot as
the only assertion. For mocks that replace what a test claims to exercise, see
`references/types.md`, *Mocks and tests that prove nothing*. Don't ask for tests
on pure refactors, generated files or config.

## 5. Record findings and get the verdict

Write `findings.json` outside the repository (a temporary directory), in the
shape `review_report.py` documents: the target (`PR #43` or `<branch> vs
<base>`), the commit, the passes that ran, the checks and their results, and
every finding with its `severity`, `pass`, `file`, `line`, `claim`, `why`,
`failure` and `fix`.

- **blocker**: a crash or blank screen on a normal path, data loss or
  corruption, a security exposure, or a red check.
- **major**: wrong behaviour on a plausible path, or a broken contract
  (a caller or the other side of the wire that no longer works).
- **minor**: a real defect on an unlikely path.
- **nit**: style or naming. It never changes the verdict. Usually leave it out.

`review_report.py` refuses any finding that isn't a nit and has no `failure`,
meaning concrete inputs or state and the wrong result they produce, and a
failed check with no blocker. If you can't write the failure, you have a
hunch, not a finding. Drop it.

| Verdict | When |
| --- | --- |
| **approve** | no blocker and no major finding |
| **request changes** | at least one blocker or major |
| **stop** | round 4 or later, and any blocker, major or minor left |

A PR review that is posted (`--post`) is the crew's review: the review-rounds
skill's `pr_scope.py --pr <N> --marker typescript-review` runs first. It refuses a
PR whose base is not the default branch (exit 3: no review, no move), says when
this head already has your verdict, and prints the round (1 plus your
request-changes verdicts since your last approve or stop) and the Captain. Give
both to `review_report.py` (`--round`, `--captain`), with `--skip-approval` when
every closing ticket is labelled `skip_approval` and `--no-move` when a second
reviewer reads the same commit. The report then names the card's move, and a
stop opens with an @mention of the Captain and what is still open.

A request-changes or stop review is also saved: `review_report.py` writes the verdict and
every finding as JSON to `~/Documents/code_reviews/<target>-<commit>.json`
(`TS_REVIEW_SAVE_DIR` picks another folder) and prints the path on stderr.
Name that path in the report. An approve saves nothing.

## 6. Report

Give the verdict, the commit reviewed, the passes that ran, the checks and
their results, and the findings ranked most severe first. On request changes,
name exactly what would turn it into an approve. An empty review is a valid
result: "nothing I can prove would break" is worth more than five nits.

Review a pull request given as a PR link or number the same way; post the report to it only when asked to:
`gh pr review <N> --comment --body-file review.md`. Always `--comment`: GitHub
won't let a PR's author approve or request changes on their own PR, and the
verdict is in the body.

After posting a crew review, move each closing ticket's card as the review
command says: stop to Ready (and email the Captain when an email connector is
available), request changes to In progress, approve to In approval or QA. With
`--no-move`, or on a review that is not posted, move nothing.

Never edit, commit or push code, not even a one-line fix: a reviewer who
patches what they review is no longer reviewing. Never create, edit or close a
ticket. If a finding deserves its own ticket, propose it
in the report.

## Rules that keep a review useful

- **Prove it or drop it.** No failure scenario, no finding.
- **tsc green is not the bar.** The question is what the types promise that
  the run-time values don't keep.
- **Taste is not a defect.** `type` vs `interface`, `function` vs arrow,
  enum vs union, import order: say nothing unless one of them breaks.
- **Blame the code, not the author.** Write "this cast drops null", not "you
  forgot".
- **Review the commit you were given.** The report names it.
