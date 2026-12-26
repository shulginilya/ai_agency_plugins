# Vercel practices

Load this when `stack.py` reports Vercel. Each practice says what to do, why,
and how to check it in the code you wrote. They follow the current Vercel docs
(Fluid compute, the Node.js runtime, `vercel.json` or `vercel.ts`). You build
and check code here; you never deploy, link a project or change its settings
unless the task says so.

## Functions

- **Write functions for Fluid compute: instances are reused and run requests
  concurrently.** Keep per-request data out of module scope, and create
  clients (database, SDK) once at module scope. Why: Fluid compute is the
  default for new projects, so one instance serves several requests at once;
  module state leaks between users, and a client per request exhausts
  connections. Check: no module-level variable holds request or user data, and
  no new client is constructed inside a handler.
- **Use the Node.js runtime, not Edge, for new functions.** Why: Vercel
  recommends migrating from edge to Node.js for performance and reliability,
  and Node.js has the full API and package support. Check: no new
  `runtime = "edge"` export or edge config without a stated reason.
- **Set `maxDuration` per function that needs it, and keep the work bounded.**
  Why: a function past its maximum duration is killed mid-work, and the
  project default is set per plan. Check: a new long-running function exports
  `maxDuration` (or sets it in `vercel.json`/`vercel.ts`), and its loops and
  calls have timeouts.
- **Run work after the response with `after()` or `waitUntil`.** In Next.js
  15.1 and later use `after()` from `next/server`; elsewhere `waitUntil` from
  `@vercel/functions`. Never leave a promise floating. Why: a function can be
  frozen once the response is sent, so a floating promise may never finish.
  Check: logging, analytics and cache warming started after the response go
  through `after()` or `waitUntil`.
- **Release pooled database connections with `attachDatabasePool`.** Why: on
  Fluid compute an idle pool keeps connections open while the instance is
  suspended; `attachDatabasePool` from `@vercel/functions` closes idle clients
  before suspension. Check: a new connection pool is passed to
  `attachDatabasePool`.
- **Keep functions near their data.** Set `regions` (default `iad1`) to the
  data's region rather than spreading functions out. Why: every query from a
  far region pays the round trip, which outweighs being near the user. Check:
  a new database or API in another region comes with a `regions` setting.

## Configuration

- **Keep project config in `vercel.json` or `vercel.ts`, in the repo.** Prefer
  `vercel.ts` with `@vercel/config` for typed config where the repo uses
  TypeScript (`vercel.mts`, `.mjs`, `.js` and `.cjs` also work); use only
  one config file. Why: config in the repo is reviewed and versioned;
  dashboard-only settings drift between environments. Check: new rewrites,
  headers, crons or function settings are in the config file the repo already
  has.
- **Put security headers and redirects in config or the framework, not code.**
  Why: platform-level headers apply to static files too, and a redirect in
  config never starts a function. Check: new static redirects and headers are
  in `vercel.json`/`vercel.ts` or `next.config`, not in a handler.

## Environment and secrets

- **Read configuration from environment variables scoped per environment.**
  Production, Preview and Development each get their own values; pull them
  locally with `vercel env pull` into `.env.local`, which stays out of git.
  Why: a production secret in Preview leaks it to every branch deploy, and a
  deployment keeps the values it was built with. Check: no secret in source,
  no `.env*.local` committed, and new variables are listed for each
  environment in the PR notes.
- **Prefer OIDC to long-lived keys for cloud access.** Exchange the Vercel OIDC
  token for short-lived credentials (AWS, GCP, Azure). Why: there is no stored
  key to leak or rotate. Check: new cloud access uses the OIDC federation
  helpers, not an access key in an environment variable.
- **Remember that changed variables need a redeploy.** Why: a deployment
  captures environment values at build time, including `CRON_SECRET`. Check:
  the PR notes say a redeploy is needed when it adds or changes a variable.

## Cron jobs

- **Secure every cron endpoint with `CRON_SECRET`.** Compare the
  `Authorization` header to `Bearer ${process.env.CRON_SECRET}` and return 401
  otherwise. Why: a cron path is a public URL anyone can call. Check: each new
  cron handler checks the header before doing work.
- **Make cron work idempotent and guard against overlap.** Why: a run longer
  than the interval can start a second instance while the first is still
  running, causing duplicates or races. Check: a new cron job uses a lock or
  an idempotent write, and finishes within its `maxDuration`.
- **Remember crons run only on the production deployment.** Why: Vercel
  invokes cron paths on the production domain only, so they never run on a
  preview. Check: anything that must be tested on a preview has another way
  to trigger it.

## Deployments

- **Assume old and new deployments overlap.** Keep Server Action, API and
  asset changes backward compatible for a release, or rely on Skew Protection
  where the project has it. Why: open tabs keep calling the deployment they
  loaded from. Check: a renamed or removed endpoint or action stays callable,
  or the PR says how skew is handled.
- **Don't weaken Deployment Protection to test.** Use the protection bypass
  for automation (`VERCEL_AUTOMATION_BYPASS_SECRET`) instead of making previews
  public. Why: previews often reach real data. Check: no change turns off
  preview protection.
