# typescript-developer

The TypeScript Developer. It builds features and fixes in Node.js, TypeScript,
React, Next.js, Vercel and eve codebases to their current best practices: it reads the project
before writing, loads only the practice checklists that apply, builds each
behaviour test-first, verifies with the repository's own checks and
self-reviews its diff against the checklists.

It is the counterpart of the TypeScript Code Reviewer, and like it a Captain
plugin, not a crew role: the crew's `developer` stays the developer in the
ticket flow. It never commits, pushes, opens pull requests, files tickets or
moves board cards; shipping is a separate step.

## What it does

| Component | Name | Purpose |
| --- | --- | --- |
| Agent | `typescript-developer` | The TypeScript Developer: implements one agreed slice in a fresh context, test-first, and reports the files changed, the red-green cycles and the checks it ran |
| Skill | `typescript-development` | Read the stack, load the practices that apply, orient and plan, build test-first, verify, self-review, report |
| Command | `/typescript-developer:implement` | Run the skill on the current branch; refuses to start on the default branch |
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
```

`stack.py` on its own:

```bash
python skills/typescript-development/scripts/stack.py [--dir <package>] [--json]
```

Exit 0 when it reported, 2 when there is no `package.json` in the folder or it
can't be read.
