# typescript-developer

The TypeScript Developer. It builds, debugs and refactors Node.js, TypeScript,
React, Next.js, Vercel and eve codebases to their current best practices: it
reads the project before writing, loads only the practice checklists that
apply, builds each behaviour test-first, diagnoses bugs against the stack's own
bug classes before fixing them test-first, refactors in compiler-checked steps,
verifies with the repository's own checks and flags suppressions an edit adds.

It is the counterpart of the TypeScript Code Reviewer. On a crew it shares the
developer role with `developer`, with the specialty `typescript`: where it is
installed, it takes implement, diagnose, fix and refactor for code whose nearest
project file is a `package.json`, and `developer` keeps the rest, with tdd,
start, verify, bisect, ship, address-review and resolve-conflicts for the whole
change. This plugin has those seven too, so it also works without `developer`, as the role's only member.
`/crew:remove-member typescript-developer` takes it off one repository's crew. Only `start`, `ship`, `address-review` and `resolve-conflicts` write to GitHub: the building
commands never push, open pull requests, file tickets or move board cards.

## What it does

| Component | Name | Purpose |
| --- | --- | --- |
| Agent | `typescript-developer` | The TypeScript Developer: implements one agreed slice in a fresh context, test-first, and reports the files changed, the red-green cycles and the checks it ran |
| Skill | `typescript-development` | Read the stack, load the practices that apply, orient and plan, build test-first, verify, self-review, report |
| Skill | `typescript-debugging` | Read the stack, reproduce (`repro.py`, pass/fail over N runs), match the stack's bug classes, prove the cause, fix test-first, check for suppressions, sweep |
| Skill | `typescript-refactoring` | Name the reason, get to green, pin behaviour, find every caller (`callers.py` and the compiler), one move at a time, report |
| Command | `/typescript-developer:implement` | Run the development skill on the current branch; refuses to start on the default branch |
| Command | `/typescript-developer:diagnose` | Prove a bug's root cause; edits nothing |
| Command | `/typescript-developer:fix` | Fix a proved cause: regression test red first, the smallest change, two-way proof, the checks, no suppressions |
| Command | `/typescript-developer:refactor` | Restructure without changing behaviour; refuses the default branch |
| Command (shared) | `/typescript-developer:tdd` | Build one behaviour, or a short list, test-first |
| Command (shared) | `/typescript-developer:verify` | Run the checks the repository declares |
| Command (shared) | `/typescript-developer:bisect` | Find the commit that introduced a regression |
| Command (shared) | `/typescript-developer:ship` | Ticket, branch, commit, pull request, card to In review |
| Command (shared) | `/typescript-developer:start` | Start a ticket: its branch from the up-to-date default branch, its card to In progress; `--worktree` works it in its own git worktree, so several sessions run at once; it claims the ticket, so no other session can start it, and moves the ticket's epic to In progress |
| Command (shared) | `/typescript-developer:address-review` | Fix a review's blockers and majors test-first, push, card back to In review |
| Command (shared) | `/typescript-developer:resolve-conflicts` | Rebase a conflicting pull request onto its base, only when asked |
| Skills (shared) | `test-driven-development`, `repo-checks`, `regression-triage`, `ship-change`, `merge-conflict-resolution`, `ticket-management` | What the shared commands run. Source: `plugins/_shared/`, the same as `developer`'s |
| Hook | `suppression_check.py` (after Write and Edit) | Reports the suppressions an edit added to a TS/JS file compared with `HEAD`: `any`, `@ts-` directives, lint disables, empty catches, skipped or focused tests, non-null `!`, `suppressHydrationWarning`. Never blocks |
| Script | `repro.py`, `suppression.py` | Run a reproduction N times; list the suppressions in a file |
| Script | `callers.py` | Files that define, import, re-export, dynamically import or mention a symbol |
| Script | `stack.py` | Package manager, declared Node.js version, TypeScript and React versions, Next.js version and router, Vercel config, eve version and agent folders, check commands, install command, references to load |

**The practices.** One checklist per area in
`skills/typescript-development/references/`, each item saying what to do,
why, and how to check it in code:

- `node.md`, for every project: built-ins before dependencies, lockfile
  discipline, async and error handling, timeouts and cancellation, input
  validation and injection, secrets and config, the event loop, structured
  logs, graceful shutdown, streaming, and testing.
- `typescript.md`, when TypeScript is used: compiler settings, validating
  boundaries, no `any` or assertions, `satisfies`, `unknown` in `catch`,
  discriminated unions and exhaustiveness, brands, `readonly`, generics, and
  type tests.
- `react.md`, when React is used: purity and immutability, hooks, keys,
  derived state, effects and their cleanup, React 19 actions, `useOptimistic`
  and `use`, Suspense and error boundaries, memoisation and the React Compiler,
  waterfalls and code splitting, accessibility, and Testing Library.

- `nextjs.md`, when Next.js is used (Next.js 16, App Router): Server and
  Client Component boundaries, `server-only`, parallel fetching and
  streaming, async request APIs, Cache Components and tag revalidation,
  Server Actions as public endpoints, the data access layer, `proxy.ts`,
  route error and loading states, `next/image` and metadata,
  `NEXT_PUBLIC_` variables, and linting without `next lint`.
- `vercel.md`, when the project deploys to Vercel: Fluid compute
  concurrency, the Node.js runtime, `maxDuration`, `after()` and
  `waitUntil`, `attachDatabasePool`, regions, `vercel.json` or `vercel.ts`,
  per-environment variables and OIDC, secured and idempotent cron jobs, skew
  between deployments, and Deployment Protection.
- `eve.md`, when the project builds eve agents: `eve init`, file paths as
  names, `defineAgent`, short instructions and skills, `defineTool` with
  schemas, safe output and retries, approval for sensitive tools,
  connections, self-contained subagent messages, sandbox network policy,
  route auth, and evals.

The Next.js, Vercel and eve checklists were written from those projects'
current docs (Next.js 16.5, eve 1.11, the Vercel docs as of December 2026).

## Usage

```bash
/typescript-developer:implement add a /health endpoint that reports the database status
/typescript-developer:implement #42 --dir apps/web
/typescript-developer:diagnose "checkout total is NaN when the cart has a coupon"
/typescript-developer:fix
/typescript-developer:refactor extract the coupon logic from CartSummary into a hook
```

`stack.py` on its own:

```bash
python skills/typescript-development/scripts/stack.py [--dir <package>] [--json]
```

Exit 0 when it reported, 2 when there is no `package.json` in the folder or it
can't be read.
